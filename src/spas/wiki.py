"""Read a GitHub Wiki snapshot pinned to a single commit."""

import hashlib
import json
import re
import ssl
from dataclasses import asdict, dataclass
from http.client import HTTPException
from io import BytesIO
from time import monotonic
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

VERSION_FILE = "wiki/public/version.json"
DIALOGUE_FILE = "WikiOutput/commissions_dialogues.json"
MAX_DIALOGUE = 64 * 1024**2
CHUNK = 64 * 1024


class WikiError(ValueError):
    pass


class Cancelled(WikiError):
    pass


def git_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value):
        raise WikiError("远端文件标识无效")
    return value


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise WikiError("服务器重定向，已中止下载。请检查数据源。")


class Http:
    def __init__(self, stopped):
        self.stopped = stopped
        self.opener = build_opener(NoRedirect(), HTTPSHandler(context=ssl.create_default_context()))
        self.deadline = monotonic() + 85

    def check(self):
        if self.stopped.is_set():
            raise Cancelled("已取消")
        if monotonic() > self.deadline:
            raise WikiError("下载超时，请稍后重试。")

    def read(self, url, limit, consume, *, expected=None, progress=None):
        for attempt in range(3):
            self.check()
            consume.seek(0)
            consume.truncate()
            try:
                self.read_once(url, limit, consume, expected=expected, progress=progress)
            except HTTPError as exc:
                exc.close()
                if exc.code in (403, 429):
                    raise WikiError("数据源暂时限流，请稍后重试。") from exc
                if exc.code < 500:
                    raise WikiError(f"数据源返回 HTTP {exc.code}，请检查仓库和分支。") from exc
            except (OSError, HTTPException) as exc:
                if isinstance(getattr(exc, "reason", None), ssl.SSLCertVerificationError):
                    raise WikiError("无法验证数据源证书，请检查系统日期和网络。") from exc
            else:
                return
            self.stopped.wait(0.3 * (attempt + 1))
        self.check()
        raise WikiError("无法连接数据源，请检查网络或使用离线导入。")

    def read_once(self, url, limit, consume, *, expected=None, progress=None):
        request = Request(
            url, headers={"User-Agent": "SPAS-Windows", "Accept-Encoding": "identity"}
        )
        with self.opener.open(request, timeout=6) as reply:
            size = int(reply.headers.get("Content-Length", "0"))
            if size > limit or (size and expected is not None and size != expected):
                raise WikiError("下载大小与远端标识不符")
            total = 0
            while True:
                self.check()
                data = reply.read1(CHUNK)
                if not data:
                    break
                total += len(data)
                if total > limit:
                    raise WikiError("下载超过大小限制")
                consume.write(data)
                if progress:
                    progress(total, expected or size)
            if (size and size != total) or (expected is not None and expected != total):
                raise WikiError("下载不完整，请重试")

    def bytes(self, url, limit):
        data = BytesIO()
        self.read(url, limit, data)
        return data.getvalue()


@dataclass(frozen=True)
class Remote:
    repository: str
    branch: str
    commit: str
    version: str
    version_blob: str
    dialogue_blob: str
    dialogue_size: int

    def metadata(self):
        return {f"wiki_{key}": str(value) for key, value in asdict(self).items()}

    def raw_url(self, path):
        return f"https://raw.githubusercontent.com/{self.repository}/{self.commit}/{path}"


def verify_blob(stream, size, expected):
    digest = hashlib.sha1(f"blob {size}\0".encode(), usedforsecurity=False)
    while chunk := stream.read(CHUNK):
        digest.update(chunk)
    if digest.hexdigest() != expected or stream.tell() != size:
        raise WikiError("下载内容与该提交的文件标识不符")


def fetch_remote(http, repository, branch, previous=None):
    api = f"https://api.github.com/repos/{repository}"
    commit_data = json.loads(http.bytes(f"{api}/commits/{quote(branch, safe='')}", 2 * 1024**2))
    commit = git_id(commit_data["sha"])
    if previous and (repository, branch, commit) == (
        previous.repository,
        previous.branch,
        previous.commit,
    ):
        return previous
    tree = git_id(commit_data["commit"]["tree"]["sha"])
    tree_data = json.loads(http.bytes(f"{api}/git/trees/{tree}?recursive=1", 12 * 1024**2))
    if tree_data.get("truncated"):
        raise WikiError("数据源索引过大，请使用离线导入。")
    files = {
        item["path"]: item
        for item in tree_data["tree"]
        if item.get("type") == "blob" and item.get("mode") == "100644"
    }
    versions = files[VERSION_FILE]
    dialogues = files[DIALOGUE_FILE]
    version_blob, dialogue_blob = git_id(versions["sha"]), git_id(dialogues["sha"])
    size = dialogues["size"]
    if type(size) is not int or not 0 < size <= MAX_DIALOGUE:
        raise WikiError("对白文件为空或超过 64 MiB。")
    snapshot = Remote(repository, branch, commit, "", version_blob, dialogue_blob, size)
    if previous and repository == previous.repository and previous.version_blob == version_blob:
        version = previous.version
    else:
        encoded = http.bytes(snapshot.raw_url(VERSION_FILE), 64 * 1024)
        verify_blob(BytesIO(encoded), len(encoded), version_blob)
        value = json.loads(encoded)
        if isinstance(value, dict):
            value = value.get("version") or value.get("game_version") or value.get("gameVersion")
        if not isinstance(value, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._+-]{0,39}", value
        ):
            raise WikiError("数据源的版本文件格式无效")
        version = value
    return Remote(repository, branch, commit, version, version_blob, dialogue_blob, size)
