"""项目服务：独立导入、几何确认、约束版本和经重新验收的实图参考。"""

from copy import deepcopy
import hashlib
from pathlib import Path
import shutil

from shapely.affinity import scale as scale_geometry
from shapely.geometry import Point, Polygon, mapping
from shapely.ops import unary_union

from layout_core.export import dxf, svg
from layout_core.model import Floor, Layout, Room, Rules, parts
from layout_core.room_shape import conforms
from layout_core.validation import metrics, validate
from layout_core.symbols import display_symbol, room_symbols
from .drawing import analyze, display_floor, entity_obstacle
from .editing import STATE_FIELDS
from .source_edit import erasure_guides
from .waste_marks import load_marks
from .storage import atomic_json, new_id, read_json, valid_id


EXAMPLES = {
    "exercise": dict(name="演练", input="演练标准输入.json",
                     report="演练闭环与床位目标对齐复验/01_演练/联合重排结果.json",
                     beds=208, note="同条件实图验证参考；零桥边、零尽端，消防条件待补充"),
    "new-block": dict(name="新块", input="新块已确认开口输入.json",
                      report="新块确认开口保留基线改进结果.json",
                      beds=148, note="A01～A04 已确认可拆；累计180秒求解参考，继续优化剩余空间"),
}


class ProjectService:
    def __init__(self, repository, examples_root=None):
        self.repo = repository
        self.examples_root = Path(examples_root).resolve() if examples_root else None

    def examples(self):
        if self.examples_root is None:
            return []
        return [dict(id=k,name=v["name"],filename=v["name"]+".dxf",beds=v["beds"],note=v["note"])
                for k,v in EXAMPLES.items()
                if (self.examples_root/v["input"]).is_file() and (self.examples_root/v["report"]).is_file()]

    def _idle(self, project):
        if project.get("active_job_id"):
            job=self.repo.job(project["active_job_id"])
            if job["status"] in ("queued","running","unknown"):
                raise ValueError("该项目正在排房，请完成或取消任务后修改")

    def initialize_workspace(self):
        with self.repo.lock:
            projects = self.repo.projects()
            if projects or any((self.repo.root/"projects").glob("*/removed.json")):
                return projects
            return [self.import_example(example["id"]) for example in self.examples()]

    def remove(self, project_id):
        with self.repo.lock:
            folder = self.repo.root/"projects"/valid_id(project_id)
            removed = folder/"removed.json"
            if removed.is_file():
                return
            self._idle(self.repo.project(project_id))
            (folder/"project.json").rename(removed)

    def _write_revision(self, project, revision, floor, scene):
        folder=self.repo.revision_dir(project["id"],revision)
        folder.mkdir(parents=True,exist_ok=True)
        if floor is not None:
            floor=Floor.from_dict(floor.to_dict())
            atomic_json(folder/"floor.json",floor.to_dict())
        scene=dict(scene)
        scene.pop("recognized_floor",None)
        scene.pop("auto_confirmed",None)
        scene.update(project_id=project["id"],revision_id=revision,
                     floor=display_floor(floor) if floor else None)
        atomic_json(folder/"scene.json",scene)

    def _recognize(self, project, revision, scale=None):
        source=self.repo.project_dir(project["id"])/"源图.dxf"
        scene=analyze(source,millimeters_per_unit=scale)
        floor=scene["recognized_floor"]
        project.update(revision_id=revision,status="ready" if floor else "needs_review",
                       unit_confirmed=scene["frame"]["unit_confirmed"],
                       geometry_confirmed=bool(floor),findings=scene["findings"])
        self._write_revision(project,revision,floor,scene)
        self.repo.save_project(project)
        return project

    def import_dxf(self, content, filename):
        filename=Path(filename.replace("\\","/")).name
        if not filename.lower().endswith(".dxf") or not filename[:-4].strip():
            raise ValueError("请选择 DXF 图纸")
        digest=hashlib.sha256(content).hexdigest()
        with self.repo.lock:
            project=self.repo.create_project(filename[:-4],filename,content,digest)
            try:
                return self._recognize(project,project["revision_id"])
            except Exception:
                shutil.rmtree(self.repo.project_dir(project["id"]))
                raise

    def _portable_floor(self, raw, project, revision, rules=None, *, edited_base=None):
        """复制已授权的标准输入，路径变更单独记账，不伪造原基准指纹。"""
        value=deepcopy(raw)
        value["source"]["path"]=str(self.repo.project_dir(project["id"])/"源图.dxf")
        if rules is not None:
            value["rules"]=rules
        approval=value.get("provenance",{}).get("demolition")
        if approval:
            base=edited_base if edited_base is not None else read_json(approval["base_input"])
            base["source"]=deepcopy(value["source"])
            if rules is not None:
                base["rules"]=rules
            base_floor=Floor.from_dict(base)
            base_path=self.repo.revision_dir(project["id"],revision)/"protected-base.json"
            atomic_json(base_path,base_floor.to_dict())
            approval["base_input"]=str(base_path)
            approval["base_case_digest"]=base_floor.digest
        return Floor.from_dict(value)

    def import_example(self, key):
        if self.examples_root is None or key not in EXAMPLES:
            raise FileNotFoundError("实图参考不存在")
        example=EXAMPLES[key]
        with self.repo.lock:
            existing=next((p for p in self.repo.projects() if p.get("reference_key")==key),None)
            if existing:
                return existing
            input_path=self.examples_root/example["input"]
            report_path=self.examples_root/example["report"]
            original=Floor.read(input_path)
            report=read_json(report_path)
            if report.get("case_digest")!=original.digest:
                raise ValueError("实图参考结果与输入指纹不一致")
            content=Path(original.source["path"]).read_bytes()
            if hashlib.sha256(content).hexdigest()!=original.source["sha256"]:
                raise ValueError("实图参考源文件已发生变化")
            project=self.repo.create_project(example["name"],example["name"]+".dxf",content,
                                             original.source["sha256"])
            try:
                revision=project["revision_id"]
                floor=self._portable_floor(original.to_dict(),project,revision)
                layout=Layout.from_dict(report["layout"])
                check=validate(floor,layout)
                actual=metrics(floor,layout)
                if not check["passed"] or actual["beds"]!=example["beds"]:
                    raise ValueError("实图参考未通过当前独立几何复核")
                scene=analyze(self.repo.project_dir(project["id"])/"源图.dxf",floor)
                scene["findings"]=["参考输入已确认边界与保护对象；实际安全出口、适用消防规则和公共配套待补充"]
                self._write_revision(project,revision,floor,scene)
                ident=new_id()
                target=self.repo.result_dir(project["id"],ident,create=True)
                adapted=dict(report,case_digest=floor.digest,metrics=actual,validation=check,
                             project_id=project["id"],revision_id=revision,reference=True,
                             reference_evidence=dict(original_case_digest=original.digest,
                               original_report_sha256=hashlib.sha256(report_path.read_bytes()).hexdigest(),
                               note=example["note"],revalidated=True))
                svg(floor,layout,target/"report.svg")
                adapted["dxf_roundtrip"]=dxf(floor,layout,target/"report.dxf")
                atomic_json(target/"report.json",adapted)
                project.update(status="ready",unit_confirmed=True,geometry_confirmed=True,
                               findings=scene["findings"],known_exits=len(floor.exits),
                               latest_result_id=ident,has_layout=True,reference=True,reference_key=key)
                self.repo.save_project(project)
            except Exception:
                shutil.rmtree(self.repo.project_dir(project["id"]))
                raise
        return project

    @staticmethod
    def _geometry_lock(project, floor):
        if project.get("reference_key") or project.get("reference"):
            return "实图参考使用原有单位和边界"
        if floor.demolition or floor.provenance.get("source_erasure") or floor.exits or not floor.public.is_empty:
            return "如需调整单位或边界，请先撤销图纸标记和拆改"
        if floor.provenance.get("exclusions"):
            return "图纸包含原始禁区，已保留原有单位和边界"
        return None

    def scene(self, project_id, revision_id=None):
        project=self.repo.project(project_id)
        revision=revision_id or project["revision_id"]
        value=read_json(self.repo.scene_path(project_id,revision))
        if value.get("floor") is not None:
            floor=Floor.read(self.repo.floor_path(project_id,revision))
            value["floor"]["geometry_lock"]=self._geometry_lock(project,floor)
            value["floor"].setdefault("exit_markers",floor.exit_markers)
            value["floor"].setdefault("available_m2",floor.available.area)
            value["floor"]["erasure_guides"]=erasure_guides(floor,value["entities"])
        return value

    def review(self, project_id, request):
        with self.repo.lock:
            project=self.repo.project(project_id)
            self._idle(project)
            if project["revision_id"]!=request.revision_id:
                raise ValueError("图纸版本已变化，请刷新后调整")
            if request.auto_boundary and request.boundary_source:
                raise ValueError("不能同时指定手绘范围和自动识别")
            source=self.repo.project_dir(project_id)/"源图.dxf"
            if hashlib.sha256(source.read_bytes()).hexdigest()!=project["source_sha256"]:
                raise ValueError("源图已变化，请重新导入")
            # 旧版未排房项目首次打开，以及修正缺失单位后，重新从源图推算范围。
            if (project["status"]=="needs_review" and not request.boundary_source
                    and not request.exclusions_source and not request.exits_source):
                return self._recognize(project,new_id(),request.millimeters_per_unit)
            old=None
            if project["status"]=="ready":
                old=Floor.read(self.repo.floor_path(project_id,request.revision_id))
                reason=self._geometry_lock(project,old)
                if reason:
                    raise ValueError(reason)
                if not request.auto_boundary and not request.boundary_source and request.millimeters_per_unit is None:
                    raise ValueError("请指定新单位或可排房边界")
            frame=read_json(self.repo.scene_path(project_id,request.revision_id))["frame"]
            scale=request.millimeters_per_unit or frame["millimeters_per_unit"]
            scene=analyze(source,millimeters_per_unit=scale,origin=frame["origin"],infer_boundary=request.auto_boundary)
            if request.millimeters_per_unit is None:
                scene["frame"].update(unit_source=frame.get("unit_source","dxf" if frame["unit_confirmed"] else "default"),
                                      unit_confirmed=frame["unit_confirmed"])
            ox,oy=scene["frame"]["origin"]
            def coordinates(points):
                return [((p.x-ox)*scale/1000,(p.y-oy)*scale/1000) for p in points]
            if request.auto_boundary:
                recognized=scene["recognized_floor"]
                if not recognized:
                    raise ValueError("未识别到唯一的可排房范围，已保留原边界")
                boundary=recognized.boundary
                if (old and boundary.equals(old.boundary) and scale==frame["millimeters_per_unit"]
                        and not request.exits_source and not request.exclusions_source):
                    return project
                extraction=recognized.provenance["extraction"]
            elif request.boundary_source:
                boundary=Polygon(coordinates(request.boundary_source))
                extraction="用户指定可排房范围"
            elif old:
                # 保留已手绘的原图范围，按新单位同步缩放边界与底图。
                ratio=scale/frame["millimeters_per_unit"]
                boundary=scale_geometry(old.boundary,xfact=ratio,yfact=ratio,origin=(0,0))
                extraction="用户调整图纸单位"
            else:
                raise ValueError("尚未识别到可排房范围，请检查图纸单位和外墙图层")
            if not boundary.is_valid or boundary.is_empty or boundary.area<4:
                raise ValueError("可排房边界必须闭合、不自交且面积至少4平方米")
            fixed,columns=[],[]
            for entity in scene["entities"]:
                role=entity["role"]
                obstacle=entity_obstacle(entity,strict=True)
                if obstacle is None:
                    continue
                (columns if role=="column" else fixed).append(obstacle)
            exclusions=[]
            for points in request.exclusions_source or []:
                polygon=Polygon(coordinates(points))
                if not polygon.is_valid or polygon.is_empty or polygon.difference(boundary).area>1e-6:
                    raise ValueError("禁区须为边界内的有效闭合范围")
                fixed.append(polygon)
                exclusions.append(mapping(polygon))
            exits=coordinates(request.exits_source) if request.exits_source is not None else []
            if any(not boundary.buffer(.05).covers(Point(xy)) for xy in exits):
                raise ValueError("出口位置超出图纸边界")
            masks=[unary_union(parts(unary_union(v).intersection(boundary))) for v in (fixed,columns)]
            floor=Floor(project["name"],boundary,*masks,Polygon(),old.rules if old else Rules(),
                        source=dict(path=str(source),sha256=project["source_sha256"],scale=scale,origin=[ox,oy]),
                        exits=[list(xy) for xy in exits],provenance=dict(
                            extraction=extraction,
                            unit_source=scene["frame"]["unit_source"],
                            exclusions=exclusions,
                            confirmed_at_revision=project["revision_id"],
                            unverified=["适用消防规则及实际疏散距离","公共配套需求"]))
            revision=new_id()
            scene["bounds"]=list(boundary.bounds)
            self._write_revision(project,revision,floor,scene)
            if old:
                history=project.get("edit_history",[])+[{k:project.get(k) for k in STATE_FIELDS}]
                project.update(edit_history=history[-30:],can_undo=True)
            project.update(revision_id=revision,status="ready",unit_confirmed=scene["frame"]["unit_confirmed"],geometry_confirmed=True,
                           known_exits=len(exits),findings=scene["findings"],latest_result_id=None,
                           has_layout=False,reference=False)
            self.repo.save_project(project)
        return project

    def update_rules(self, project_id, request):
        with self.repo.lock:
            project=self.repo.project(project_id)
            self._idle(project)
            if project["revision_id"]!=request.revision_id:
                raise ValueError("图纸版本已变化，请刷新后修改")
            old=Floor.read(self.repo.floor_path(project_id,project["revision_id"]))
            rules=request.rules.model_dump()
            Rules(**rules)
            if old.to_dict()["rules"]==rules:
                return project
            revision=new_id()
            floor=self._portable_floor(old.to_dict(),project,revision,rules)
            self._write_revision(project,revision,floor,self.scene(project_id))
            project.update(revision_id=revision,latest_result_id=None,has_layout=False,reference=False)
            self.repo.save_project(project)
        return project

    def layout(self, project_id, result_id=None):
        project=self.repo.project(project_id)
        ident=result_id or project["latest_result_id"]
        if ident is None:
            raise FileNotFoundError("项目尚无完整方案")
        report=read_json(self.repo.result_dir(project_id,ident)/"report.json")
        rooms,shape_issues,desk_issues=[],[],[]
        desk_count=loft_beds=0
        for room in report["layout"]["rooms"]:
            parsed=Room.from_dict(room)
            if not conforms(parsed):
                shape_issues.append(parsed.id)
            symbols,label=room_symbols(parsed,report["rules"]["bed_access"])
            desks=[s["desk"] for s in symbols if "desk" in s]
            if len(desks)!=parsed.count:
                desk_issues.append(parsed.id)
            desk_count+=len(desks)
            loft_beds+=sum(d["loft"] for d in desks)
            rooms.append(dict(room,bed_symbols=[display_symbol(symbol) for symbol in symbols],
                              label_point=[label.x,label.y]))
        return dict(project_id=project_id,revision_id=report["revision_id"],result_id=ident,
                    waste_marks=load_marks(self.repo,project_id,ident),
                    reference=report.get("reference",False),
                    metrics=dict(report["metrics"],desk_count=desk_count,loft_beds=loft_beds),
                    validation=dict(report["validation"],shape_violations=shape_issues,desk_issues=desk_issues),layout=dict(rooms=rooms,
                        corridor=report["layout"]["corridor"],centerlines=report["layout"]["centerlines"]),
                    seconds=report["elapsed_seconds"],budget_seconds=report["budget_seconds"],
                    case_digest=report["case_digest"])

    def export_copy(self, project_id, result_id):
        directory=self.repo.result_dir(project_id,result_id)
        report_path=directory/"report.json"
        report=read_json(report_path)
        floor=Floor.read(self.repo.floor_path(project_id,report["revision_id"]))
        if report["case_digest"]!=floor.digest or not report["validation"]["passed"]:
            raise ValueError("该方案与当前保存版本不符或尚未通过几何核验")
        presentation=directory/"presentation.json"
        expected=hashlib.sha256(report_path.read_bytes()).hexdigest()
        target=directory/"presentation.dxf"
        with self.repo.lock:
            previous=read_json(presentation) if presentation.is_file() else {}
            if previous.get("version")!=6 or previous.get("report_sha256")!=expected or not target.is_file():
                result=dxf(floor,Layout.from_dict(report["layout"]),target)
                atomic_json(presentation,dict(version=6,report_sha256=expected,roundtrip=result))
        return target

    def unused_regions(self, project_id):
        project=self.repo.project(project_id)
        floor=Floor.read(self.repo.floor_path(project_id,project["revision_id"]))
        unused=floor.available
        if project["latest_result_id"]:
            report=read_json(self.repo.result_dir(project_id,project["latest_result_id"])/"report.json")
            if report["case_digest"]!=floor.digest:
                raise ValueError("方案与当前图纸版本不一致")
            layout=Layout.from_dict(report["layout"])
            unused=unused.difference(unary_union([layout.corridor]+[r.envelope for r in layout.rooms]))
        polygons=sorted(parts(unused),key=lambda p:-p.area)
        return [dict(id=f"R{i+1:03d}",area_m2=p.area,bounds=list(p.bounds),geometry=mapping(p),
                     note="待搜索空间；面积不代表可直接放入床位" if p.area>=floor.rules.area_per_bed
                          else "小于单床最低净面积") for i,p in enumerate(polygons) if p.area>1e-6]
