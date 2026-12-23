"""Keeps one snapshot in a PRIVATE GitHub repo.

Every save is a new commit WITHOUT a parent, and the data branch is moved to it,
so old copies (including deleted memories) do not pile up in the branch history.
"""
import base64
import gzip
import json
import urllib.error
import urllib.request

FILE = "data.json.gz"


class NotFound(Exception):
    pass


def github_request(token):
    def request(method, path, body=None):
        req = urllib.request.Request(
            "https://api.github.com" + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                     "User-Agent": "myra-db-api"})
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise NotFound(path) from None
            raise RuntimeError(f"GitHub {method} failed: HTTP {exc.code}") from None
    return request


class GitHubSync:
    def __init__(self, repo, request, branch="myra-data"):
        self.base, self.request, self.branch = f"/repos/{repo}", request, branch

    def load(self):
        """Return saved data, or None only if the repo is reachable and has no snapshot yet.

        Any other problem raises, so an empty database can never overwrite real data.
        """
        info = self.request("GET", self.base)  # wrong token or name raises here
        if not info.get("private"):
            raise RuntimeError("The data repo must be PRIVATE")
        try:
            ref = self.request("GET", f"{self.base}/git/ref/heads/{self.branch}")
        except NotFound:
            return None
        commit = self.request("GET", f"{self.base}/git/commits/{ref['object']['sha']}")
        tree = self.request("GET", f"{self.base}/git/trees/{commit['tree']['sha']}")
        sha = next(item["sha"] for item in tree["tree"] if item["path"] == FILE)
        blob = self.request("GET", f"{self.base}/git/blobs/{sha}")
        return json.loads(gzip.decompress(base64.b64decode(blob["content"])))

    def save(self, data):
        packed = gzip.compress(json.dumps(data, ensure_ascii=False).encode())
        blob = self.request("POST", f"{self.base}/git/blobs",
                            {"content": base64.b64encode(packed).decode(), "encoding": "base64"})
        tree = self.request("POST", f"{self.base}/git/trees",
                            {"tree": [{"path": FILE, "mode": "100644", "type": "blob", "sha": blob["sha"]}]})
        commit = self.request("POST", f"{self.base}/git/commits",
                              {"message": "MYRA data snapshot", "tree": tree["sha"], "parents": []})
        try:
            self.request("GET", f"{self.base}/git/ref/heads/{self.branch}")
        except NotFound:
            self.request("POST", f"{self.base}/git/refs", {"ref": f"refs/heads/{self.branch}", "sha": commit["sha"]})
        else:
            self.request("PATCH", f"{self.base}/git/refs/heads/{self.branch}", {"sha": commit["sha"], "force": True})
