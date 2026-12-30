"""
Desktop app wrapper -- component 5's final piece. Starts the backend API
server (uvicorn, in a background thread) and opens the frontend in a
native OS window via pywebview instead of a browser tab: no address
bar, no tabs, its own window and taskbar presence.

telegram_listener.py is intentionally NOT started by this script -- it
stays a separate process you run on its own, same as throughout this
project. This wrapper only owns the backend server + the window showing
the frontend.

Run:
    python desktop_app.py

(with telegram_listener.py running separately, same as before)
"""
import threading

import uvicorn
import webview


def run_server():
    uvicorn.run("backend_api:app", host="127.0.0.1", port=8000, log_level="warning")


if __name__ == "__main__":
    server_thread = threading.Thread(target=run_server, daemon=True)
    server_thread.start()

    webview.create_window(
        "Trade Dashboard",
        "http://127.0.0.1:8000/",
        width=1400,
        height=900,
        min_size=(900, 600),
    )
    webview.start()
