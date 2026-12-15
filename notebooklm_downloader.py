"""NotebookLM Studio 생성 파일 자동 다운로더.

일반 Chrome(또는 Edge)을 원격 디버깅 포트로 실행해 Google 로그인 차단
("브라우저 또는 앱이 안전하지 않을 수 있습니다")을 피하고,
사용자가 로그인 및 노트북 선택 후 Enter를 누르면 Playwright CDP로 연결해
Studio 패널의 모든 완료 항목을 순차 다운로드한다.
동일한 파일명이 이미 존재하면 `_1`, `_2` 순서로 접미사를 붙여 저장한다.
"""

from __future__ import annotations

import argparse
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Optional

from playwright.sync_api import (
    Download,
    Page,
    TimeoutError as PlaywrightTimeoutError,
    sync_playwright,
)

DEFAULT_OUTPUT_DIR = Path(r"Z:\0.만화")
DEFAULT_URL = "https://notebooklm.google.com/"
INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

BROWSER_CANDIDATES = (
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
)


def sanitize_filename(name: str, fallback: str = "notebooklm_file") -> str:
    """Windows 파일명에서 허용되지 않는 문자를 안전한 밑줄로 치환한다."""
    cleaned = INVALID_FILENAME_CHARS.sub("_", name).strip().strip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned or fallback


def get_unique_path(dest_dir: Path, filename: str) -> Path:
    """대상 폴더에 같은 파일명이 있으면 `_1`, `_2`를 붙여 고유 경로를 반환한다."""
    path_obj = Path(filename)
    stem = path_obj.stem
    suffix = path_obj.suffix
    candidate = dest_dir / f"{stem}{suffix}"
    counter = 1
    while candidate.exists():
        candidate = dest_dir / f"{stem}_{counter}{suffix}"
        counter += 1
    return candidate


def resolve_target_filename(suggested: str, item_title: str) -> str:
    """화면에 표시된 Studio 항목 제목을 파일명으로 사용하고, 확장자만 다운로드 응답에서 가져온다."""
    suggested = (suggested or "").strip()
    ext = Path(suggested).suffix
    if not ext and suggested.lower() in {"pdf", "mp3", "wav", "mp4", "png", "jpg", "jpeg"}:
        ext = f".{suggested.lower()}"
    if not ext:
        ext = ".pdf"

    base = sanitize_filename(item_title)
    if Path(base).suffix.lower() == ext.lower():
        return base
    return f"{base}{ext}"


def find_browser_executable() -> Path:
    """시스템에 설치된 일반 Chrome 또는 Edge 실행 파일 경로를 찾는다."""
    for candidate in BROWSER_CANDIDATES:
        if candidate.exists():
            return candidate
    raise FileNotFoundError(
        "Chrome 또는 Edge 실행 파일을 찾을 수 없습니다. Chrome을 설치한 뒤 다시 시도하세요."
    )


def find_free_port() -> int:
    """로컬에서 사용 가능한 빈 TCP 포트를 반환한다."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_cdp_ready(port: int, timeout_sec: float = 15.0) -> None:
    """브라우저의 CDP 엔드포인트가 응답할 때까지 대기한다."""
    url = f"http://127.0.0.1:{port}/json/version"
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.25)
    raise TimeoutError(f"브라우저 원격 디버깅 포트({port}) 연결에 실패했습니다.")


def launch_real_browser(profile_dir: Path, start_url: str) -> tuple[subprocess.Popen, int]:
    """자동화 플래그 없이 일반 Chrome/Edge 프로세스를 실행한다."""
    browser_exe = find_browser_executable()
    profile_dir.mkdir(parents=True, exist_ok=True)
    port = find_free_port()

    cmd = [
        str(browser_exe),
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--new-window",
        start_url,
    ]
    proc = subprocess.Popen(cmd)
    wait_for_cdp_ready(port)
    return proc, port


def find_notebook_page(pages: list[Page]) -> Page:
    """열려 있는 탭 중 NotebookLM 노트북 페이지를 우선 선택한다."""
    for p in pages:
        if "notebook.google.com/notebook/" in p.url or "notebooklm.google.com/notebook/" in p.url:
            return p
    for p in pages:
        if "notebook.google.com" in p.url or "notebooklm.google.com" in p.url:
            return p
    if not pages:
        raise RuntimeError("열려 있는 브라우저 탭을 찾을 수 없습니다.")
    return pages[0]


def ensure_studio_tab_open(page: Page) -> None:
    """좁은 화면 등에서 Studio 탭이 접혀 있으면 클릭하여 연다."""
    studio_tab = page.get_by_role("tab", name=re.compile(r"^Studio$", re.I))
    if studio_tab.count() > 0:
        try:
            if studio_tab.first.get_attribute("aria-selected") != "true":
                studio_tab.first.click()
                page.wait_for_timeout(500)
        except Exception:
            pass


def extract_item_info(item_locator) -> dict:
    """Studio 항목의 제목, 타입, 생성 중 여부, 더보기 버튼 유무를 추출한다."""
    return item_locator.evaluate(
        """(el) => {
            const itemDiv = el.querySelector('[data-testid="artifact-item"]');
            const openBtn = el.querySelector('[data-testid="artifact-open-button"]');
            const titleEl = el.querySelector('[data-testid="artifact-title"]');
            const moreBtn = el.querySelector('[data-testid="artifact-more-button"] button');
            return {
                title: (titleEl ? titleEl.textContent : '').replace(/\\s+/g, ' ').trim(),
                type: openBtn ? (openBtn.getAttribute('aria-description') || '') : '',
                generating: itemDiv ? (itemDiv.getAttribute('data-generating') === 'true') : false,
                hasMore: Boolean(moreBtn),
            };
        }"""
    )


def trigger_download_and_save(
    page: Page,
    click_action,
    output_dir: Path,
    item_title: str,
) -> Optional[Path]:
    """다운로드 메뉴 클릭 후 현재 페이지 또는 팝업 탭에서 파일을 받아 저장한다."""
    captured: list[Download] = []
    popups: list[Page] = []

    def on_download(dl: Download) -> None:
        captured.append(dl)

    def on_popup(popup: Page) -> None:
        popups.append(popup)
        popup.on("download", on_download)

    page.on("download", on_download)
    page.on("popup", on_popup)
    try:
        click_action()
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline:
            if captured:
                dl = captured[0]
                filename = resolve_target_filename(dl.suggested_filename, item_title)
                dest_path = get_unique_path(output_dir, filename)
                dl.save_as(str(dest_path))
                return dest_path
            page.wait_for_timeout(200)
        return None
    finally:
        page.remove_listener("download", on_download)
        page.remove_listener("popup", on_popup)
        for p in popups:
            try:
                p.remove_listener("download", on_download)
                if not p.is_closed():
                    p.close()
            except Exception:
                pass
        try:
            page.bring_to_front()
        except Exception:
            pass


def close_viewer_if_open(page: Page) -> None:
    """항목 뷰어가 열려 있으면 닫기 버튼 또는 Esc로 닫는다."""
    close_btn = page.locator(
        'button[aria-label*="닫기"], button[aria-label*="Close"]'
    )
    if close_btn.count() > 0:
        try:
            close_btn.first.click(force=True)
            page.wait_for_timeout(400)
            return
        except Exception:
            pass
    try:
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
    except Exception:
        pass


def download_via_more_menu(
    page: Page, item_locator, output_dir: Path, item_title: str
) -> Optional[Path]:
    """목록의 `더보기(⋮)` 메뉴를 통해 다운로드를 실행한다."""
    more_btn = item_locator.locator('[data-testid="artifact-more-button"] button')
    more_btn.scroll_into_view_if_needed()
    more_btn.click(force=True)

    menu = page.get_by_role("menu")
    menu.wait_for(state="visible", timeout=5000)
    dl_item = menu.get_by_role("menuitem", name=re.compile(r"다운로드|Download", re.I))
    if dl_item.count() == 0:
        page.keyboard.press("Escape")
        return None

    return trigger_download_and_save(
        page, lambda: dl_item.first.click(), output_dir, item_title
    )


def download_via_viewer(
    page: Page, item_locator, output_dir: Path, item_title: str
) -> Optional[Path]:
    """미열람 등으로 `더보기` 버튼이 없을 때 뷰어를 열어 다운로드를 실행한다."""
    open_btn = item_locator.locator('[data-testid="artifact-open-button"]')
    open_btn.scroll_into_view_if_needed()
    open_btn.click(force=True)
    page.wait_for_timeout(1200)

    try:
        viewer_more = page.locator(
            'button[aria-label="옵션 더보기"], button[aria-label="More options"]'
        )
        if viewer_more.count() > 0:
            viewer_more.first.click(force=True)
            menu = page.get_by_role("menu")
            menu.wait_for(state="visible", timeout=5000)
            dl_item = menu.get_by_role(
                "menuitem", name=re.compile(r"다운로드|Download", re.I)
            )
            if dl_item.count() > 0:
                return trigger_download_and_save(
                    page, lambda: dl_item.first.click(), output_dir, item_title
                )
            page.keyboard.press("Escape")

        direct_dl = page.locator(
            'button[aria-label*="다운로드"], button[aria-label*="Download"]'
        )
        if direct_dl.count() > 0:
            return trigger_download_and_save(
                page, lambda: direct_dl.first.click(force=True), output_dir, item_title
            )
        return None
    finally:
        close_viewer_if_open(page)


def download_studio_items(page: Page, output_dir: Path) -> None:
    """현재 열린 노트북의 Studio 항목을 순회하며 모두 다운로드한다."""
    output_dir.mkdir(parents=True, exist_ok=True)
    page.bring_to_front()
    ensure_studio_tab_open(page)

    items = page.locator(".artifact-library-ungrouped-items artifact-library-item")
    total = items.count()
    if total == 0:
        print("Studio 패널에서 다운로드할 항목을 찾지 못했습니다.")
        return

    print(f"총 {total}개의 Studio 항목을 발견했습니다. 순차 다운로드를 시작합니다.\n")
    saved_count = 0
    skipped_count = 0

    for idx in range(total):
        item = items.nth(idx)
        info = extract_item_info(item)
        title = info["title"] or f"항목_{idx + 1}"
        prefix = f"[{idx + 1}/{total}] {title}"

        if info["generating"]:
            print(f"{prefix} -> 아직 생성 중이므로 건너뜁니다.")
            skipped_count += 1
            continue

        try:
            dest_path: Optional[Path] = None
            if info["hasMore"]:
                dest_path = download_via_more_menu(page, item, output_dir, title)
            if dest_path is None:
                dest_path = download_via_viewer(page, item, output_dir, title)

            if dest_path is None:
                print(f"{prefix} -> 다운로드 메뉴가 없어 건너뜁니다.")
                skipped_count += 1
                continue

            saved_count += 1
            print(f"{prefix} -> 저장 완료: {dest_path}")
        except PlaywrightTimeoutError as exc:
            print(f"{prefix} -> 시간 초과로 실패: {exc}")
            skipped_count += 1
        except Exception as exc:
            print(f"{prefix} -> 오류 발생: {exc}")
            skipped_count += 1

    print(f"\n완료: 총 {saved_count}개 저장, {skipped_count}개 건너뜀 (저장 폴더: {output_dir})")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="NotebookLM Studio 생성 파일을 지정 폴더로 자동 다운로드합니다."
    )
    parser.add_argument(
        "--url",
        default=DEFAULT_URL,
        help="열어둘 NotebookLM URL (기본값: https://notebooklm.google.com/)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=r"저장할 폴더 경로 (기본값: Z:\0.만화)",
    )
    parser.add_argument(
        "--profile",
        default="default",
        help="Google 계정별 브라우저 프로필 이름 (예: account1, account2)",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    profile_dir = Path(__file__).resolve().parent / ".notebooklm_profiles" / args.profile

    proc, port = launch_real_browser(profile_dir, args.url)
    try:
        print("=" * 60)
        print("1. 열린 일반 Chrome 창에서 Google 로그인 및 노트북을 선택하세요.")
        print("   (자동화 플래그 없이 실행되어 Google 로그인이 차단되지 않습니다.)")
        print(f"2. 저장 폴더: {args.out}")
        print("3. 노트북이 열리면 이 터미널에서 Enter 키를 누르세요.")
        print("=" * 60)
        input()

        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            try:
                context = browser.contexts[0]
                page = find_notebook_page(context.pages)
                download_studio_items(page, args.out)
            finally:
                browser.close()
    finally:
        if proc.poll() is None:
            proc.terminate()
    return 0


if __name__ == "__main__":
    sys.exit(main())
