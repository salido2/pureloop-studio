"""
PureLoop Studio — Entry Point
"""

import tkinter as tk
from ui_studio import PureLoopStudioApp


def main() -> None:
    root = tk.Tk()
    PureLoopStudioApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
