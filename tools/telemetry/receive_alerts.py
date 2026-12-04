"""Keep an inspectable local log of Alertmanager delivery and recovery notices."""
import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Receiver(BaseHTTPRequestHandler):
    timeout = 5

    def do_POST(self):
        if self.path != "/alerts":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
            if not 0 < length <= 128 * 1024:
                raise ValueError
            body = json.loads(self.rfile.read(length))
            status = body["status"]
            if status not in {"firing", "resolved"}:
                raise ValueError
            alerts = [
                {"status": alert["status"], "labels": alert["labels"],
                 "starts_at": alert["startsAt"], "ends_at": alert["endsAt"]}
                for alert in body["alerts"]
            ]
        except (ValueError, KeyError, TypeError, TimeoutError):
            self.send_error(HTTPStatus.BAD_REQUEST)
            return
        print(json.dumps({"status": status, "alerts": alerts}), flush=True)
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()


if __name__ == "__main__":
    with ThreadingHTTPServer(("0.0.0.0", 18081), Receiver) as server:
        server.serve_forever()
