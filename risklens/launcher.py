import threading
import webbrowser

import uvicorn


def run(host: str = "127.0.0.1", port: int = 8000) -> None:
    url = f"http://{host}:{port}/"
    server = uvicorn.Server(uvicorn.Config("risklens.web:app", host=host, port=port))
    stopped = threading.Event()

    def open_when_ready() -> None:
        while not stopped.wait(0.1):
            if server.started:
                try:
                    if webbrowser.open(url):
                        return
                except (webbrowser.Error, OSError):
                    pass
                print(f"Open {url} in your browser.")
                return

    threading.Thread(target=open_when_ready, daemon=True).start()
    try:
        server.run()
    finally:
        stopped.set()


if __name__ == "__main__":
    run()
