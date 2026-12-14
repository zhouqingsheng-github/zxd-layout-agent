"""受项目 ID 约束的本地存储；原始图纸只写一次，版本与结果另存。"""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import uuid


def now():
    return datetime.now(timezone.utc).isoformat()


def new_id():
    return uuid.uuid4().hex


def valid_id(value):
    if not isinstance(value,str) or not re.fullmatch(r"[a-f0-9]{32}",value):
        raise ValueError("资源标识不合法")
    return value


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def atomic_json(path, value):
    target = Path(path)
    target.parent.mkdir(parents=True,exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".write-",dir=target.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as stream:
            json.dump(value,stream,ensure_ascii=False,allow_nan=False,separators=(",",":"))
        os.replace(temporary,target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class Repository:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True,exist_ok=True)
        self.lock = threading.RLock()
        for name in ("projects","jobs"):
            (self.root/name).mkdir(exist_ok=True)

    def project_dir(self, ident):
        path = self.root/"projects"/valid_id(ident)
        if not (path/"project.json").is_file():
            raise FileNotFoundError("项目不存在")
        return path

    def project(self, ident):
        return read_json(self.project_dir(ident)/"project.json")

    def save_project(self, value):
        with self.lock:
            value["updated_at"] = now()
            atomic_json(self.project_dir(value["id"])/"project.json",value)

    def create_project(self, name, filename, source_bytes, source_hash):
        ident = new_id()
        folder = self.root/"projects"/ident
        folder.mkdir()
        (folder/"revisions").mkdir()
        (folder/"results").mkdir()
        source = folder/"源图.dxf"
        with source.open("xb") as stream:
            stream.write(source_bytes)
        value = dict(id=ident,name=name,filename=filename,source_sha256=source_hash,
                     created_at=now(),updated_at=now(),status="needs_review",
                     revision_id=new_id(),unit_confirmed=False,geometry_confirmed=False,
                     known_exits=0,findings=[],latest_result_id=None,active_job_id=None,
                     has_layout=False,reference=False)
        atomic_json(folder/"project.json",value)
        return value

    def projects(self):
        result = []
        with self.lock:
            for path in (self.root/"projects").glob("*/project.json"):
                result.append(read_json(path))
        return sorted(result,key=lambda v:v["updated_at"],reverse=True)

    def revision_dir(self, project_id, revision_id):
        return self.project_dir(project_id)/"revisions"/valid_id(revision_id)

    def floor_path(self, project_id, revision_id):
        path = self.revision_dir(project_id,revision_id)/"floor.json"
        if not path.is_file():
            raise ValueError("尚未确认可排房几何")
        return path

    def scene_path(self, project_id, revision_id):
        return self.revision_dir(project_id,revision_id)/"scene.json"

    def result_dir(self, project_id, result_id, create=False):
        path = self.project_dir(project_id)/"results"/valid_id(result_id)
        if create:
            path.mkdir(exist_ok=True)
        elif not path.is_dir():
            raise FileNotFoundError("方案不存在")
        return path

    def job_dir(self, ident, create=False):
        path = self.root/"jobs"/valid_id(ident)
        if create:
            path.mkdir(exist_ok=False)
        elif not path.is_dir():
            raise FileNotFoundError("任务不存在")
        return path

    def job(self, ident):
        return read_json(self.job_dir(ident)/"job.json")

    def save_job(self, value):
        atomic_json(self.job_dir(value["id"])/"job.json",value)

    def jobs(self, project_id=None):
        if project_id is not None:
            valid_id(project_id)
        values = [read_json(p) for p in (self.root/"jobs").glob("*/job.json")]
        if project_id is not None:
            values = [v for v in values if v["project_id"]==project_id]
        return sorted(values,key=lambda v:v["created_at"],reverse=True)
