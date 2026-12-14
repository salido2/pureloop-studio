"""
PureLoop Studio — Entry Point
"""

import ctypes
import tkinter as tk
from ui_studio import PureLoopStudioApp


def main() -> None:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PureLoop.Studio.App")
    except Exception:
        pass
    root = tk.Tk()
    PureLoopStudioApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
