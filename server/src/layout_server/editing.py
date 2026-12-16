"""可撤销的画布编辑；公区进入几何合同，原图始终保留。"""

from copy import deepcopy

from shapely.geometry import Point, Polygon, box, mapping, shape
from shapely.ops import unary_union

from layout_core.model import Floor, Layout, parts
from layout_core.validation import LENGTH_TOL, metrics, validate
from .storage import atomic_json, new_id, now, read_json
from .manual_demolition import prepare as prepare_demolition
from .manual_demolition import recognize
from .source_edit import erase_sources
from .waste_marks import remeasure_marks


STATE_FIELDS=("revision_id","latest_result_id","has_layout","reference","status","findings","known_exits","unit_confirmed")


def _fill_forbidden(floor, selection, original_public, areas, operation):
    # 遮挡整个片区，内部的墙、柱留在底图。可用面积由 Floor.available 统一扣除，避免重复计量。
    reserved = unary_union([original_public, *(
        shape(a["geometry"]) for a in areas if a["kind"] != "forbidden"
    )])
    clipped = selection.intersection(floor.boundary).difference(reserved)
    patches = parts(clipped)
    if not patches or clipped.area < 1e-6:
        raise ValueError("框内没有可填充的范围，请框住边界内尚未划为公区的部分")
    mask = unary_union(patches)
    if mask.difference(floor.public).area < 1e-6:
        raise ValueError("这个范围已经是禁区了")
    kept, merged = [], []
    for area in areas:
        if area["kind"] == "forbidden" and mask.intersects(shape(area["geometry"])):
            merged.append(area)
        else:
            kept.append(area)
    operation.update(merged_ids=[a["id"] for a in merged],
                     added_m2=mask.intersection(floor.available).area)
    return unary_union([mask, *(shape(a["geometry"]) for a in merged)]), kept


class DrawingEditor:
    def __init__(self, projects):
        self.projects=projects
        self.repo=projects.repo

    @staticmethod
    def _source_groups(scene):
        groups={}
        for entity in scene["entities"]:
            groups.setdefault(entity["source_handle"],[]).append(entity)
        return groups

    def preview_demolition(self, project_id, request):
        with self.repo.lock:
            project=self.repo.project(project_id)
            self.projects._idle(project)
            if project["revision_id"]!=request.revision_id or project["status"]!="ready":
                raise ValueError("图纸版本已变化或尚未识别到可排房范围")
            floor=Floor.read(self.repo.floor_path(project_id,request.revision_id))
            scene=self.projects.scene(project_id)
        selection=Polygon([(p.x,p.y) for p in request.polygon])
        return recognize(floor,scene,selection).preview

    def apply(self, project_id, request, *, confirmed_selection=None):
        with self.repo.lock:
            project=self.repo.project(project_id)
            self.projects._idle(project)
            if project["revision_id"]!=request.revision_id:
                raise ValueError("图纸版本已变化，请刷新后编辑")
            if request.action=="undo":
                history=project.get("edit_history",[])
                if not history:
                    raise ValueError("没有可撤销的编辑")
                state=history.pop()
                restored=Floor.read(self.repo.floor_path(project_id,state["revision_id"]))
                project.update(state,edit_history=history,can_undo=bool(history),known_exits=len(restored.exits))
                self.repo.save_project(project)
                return project
            if project["status"]!="ready":
                raise ValueError("尚未识别到可排房范围，请检查图纸单位和外墙图层")
            floor=Floor.read(self.repo.floor_path(project_id,project["revision_id"]))
            scene=self.projects.scene(project_id)
            value=deepcopy(floor.to_dict())
            provenance=value["provenance"]
            areas=deepcopy(provenance.get("public_areas",[]))
            original_public=shape(provenance.get("original_public",mapping(floor.public.difference(
                unary_union([shape(a["geometry"]) for a in areas])))))
            removed_rooms=set()
            edited_base=None
            operation=dict(action=request.action,at=now())
            revision=new_id()
            report=read_json(self.repo.result_dir(project_id,project["latest_result_id"])/"report.json") if project["latest_result_id"] else None
            existing=Layout.from_dict(report["layout"]) if report else None
            selection=Polygon([(p.x,p.y) for p in request.polygon]) if request.polygon else None
            if request.action!="demolish" and selection is not None and (
                    not selection.is_valid or selection.is_empty or selection.area<1e-6):
                raise ValueError("编辑范围须为有效闭合多边形")
            if request.action=="draw_public":
                names={"lobby":"大堂","reception":"前台","toilet":"卫生区域","forbidden":"禁区"}
                if request.kind not in names or selection is None:
                    raise ValueError("请标出大堂、前台、卫生区域或禁区的完整范围")
                if request.kind=="forbidden":
                    selection,areas=_fill_forbidden(floor,selection,original_public,areas,operation)
                elif selection.area<.5 or selection.difference(floor.boundary).area>1e-6:
                    raise ValueError("公区须位于可排边界内且面积至少0.5平方米")
                elif any(selection.intersection(shape(a["geometry"])).area>1e-6 for a in areas):
                    raise ValueError("新公区与已画公区重叠，请先抹除或撤销原范围")
                name=names[request.kind]
                ident=new_id()
                label=max(parts(selection),key=lambda p:p.area).representative_point()
                areas.append(dict(id=ident,kind=request.kind,name=name,geometry=mapping(selection),
                                  label_point=[label.x,label.y]))
                operation.update(kind=request.kind,area_m2=selection.area,id=ident)
            elif request.action=="demolish":
                if request.confirm_non_load_bearing is not True:
                    raise ValueError("请先确认标红墙线属于允许拆改的非承重隔墙")
                if not request.preview_id:
                    raise ValueError("请刷新工作台，重新框选并查看墙线预览")
                value, audit=prepare_demolition(floor,scene,selection,
                    self.repo.revision_dir(project_id,revision)/"protected-base.json",request.preview_id)
                provenance=value["provenance"]
                operation.update(audit)
            elif request.action=="mark_exit":
                if request.confirm_actual_exit is not True or request.point is None:
                    raise ValueError("请按现场或已核实图纸确认实际安全出口后标注")
                markers=deepcopy(floor.exit_markers)
                if len(markers)>=50:
                    raise ValueError("一张图纸最多记录50处安全出口")
                point=[request.point.x,request.point.y]
                if not floor.available.buffer(LENGTH_TOL).covers(Point(point)):
                    raise ValueError("出口须位于可排范围的净开口内；请放大选择门洞位置，不能落在保护墙、柱或禁区上")
                if any(Point(marker["point"]).distance(Point(point))<.05 for marker in markers):
                    raise ValueError("此处已有出口标记，请检查现有标记")
                sequence=provenance.get("exit_sequence",0)
                if isinstance(sequence,bool) or not isinstance(sequence,int) or sequence<0:
                    raise ValueError("出口标记序号记录无效")
                sequence=max([sequence]+[int(m["id"][1:]) for m in markers])+1
                if sequence>999999:
                    raise ValueError("出口标记序号已超出范围")
                ident=f"E{sequence:02d}"
                markers.append(dict(id=ident,point=point,confirmed_actual_exit=True,
                                    origin="用户按现场或已核实图纸确认",confirmed_at=operation["at"]))
                provenance.update(exit_markers=markers,exit_sequence=sequence)
                value["exits"]=[m["point"] for m in markers]
                operation.update(id=ident,point=point,confirmed_actual_exit=True)
            elif request.action=="remove_exit":
                markers=deepcopy(floor.exit_markers)
                marker=next((m for m in markers if m["id"]==request.target_id),None)
                if marker is None:
                    raise ValueError("出口标记不存在，请刷新图纸")
                markers=[m for m in markers if m["id"]!=request.target_id]
                provenance["exit_markers"]=markers
                value["exits"]=[m["point"] for m in markers]
                operation.update(id=marker["id"],point=marker["point"])
            elif request.action=="erase":
                if selection is None and not (request.target_type and request.target_id) and not confirmed_selection:
                    raise ValueError("请选择对象或框选完整对象")
                removed_exits=[]
                if selection is not None and floor.exit_markers:
                    retained_exits=[]
                    for marker in floor.exit_markers:
                        if selection.covers(Point(marker["point"])):
                            removed_exits.append(marker["id"])
                        else:
                            retained_exits.append(marker)
                    if removed_exits:
                        provenance["exit_markers"]=retained_exits
                        value["exits"]=[item["point"] for item in retained_exits]
                kept=[]
                deleted_areas=[]
                for area in areas:
                    selected=(request.target_type=="public" and request.target_id==area["id"]) or (
                        selection is not None and selection.buffer(1e-6).covers(shape(area["geometry"])))
                    if selected:
                        deleted_areas.append(area["id"])
                    else:
                        kept.append(area)
                areas=kept
                if existing and (request.include_rooms or request.target_type=="room"):
                    removed_rooms={room.id for room in existing.rooms if
                        (request.target_type=="room" and request.target_id==room.id) or
                        (selection is not None and selection.buffer(1e-6).covers(room.envelope))}
                groups=self._source_groups(scene)
                selected_handles=set()
                guides=scene["floor"]["erasure_guides"]
                remnants=[]
                if confirmed_selection:
                    # 助手只传入已确认的对象集合，不把预览框当作画布全图层抹除。
                    selected_handles=set(confirmed_selection.get("handles", []))
                    removed_rooms=set(confirmed_selection.get("room_ids", []))
                    remnant_ids=set(confirmed_selection.get("remnants", []))
                    remnants=[item for item in guides["remnants"] if item["id"] in remnant_ids]
                    if (not selected_handles.issubset(groups) or len(remnants)!=len(remnant_ids)
                            or not removed_rooms.issubset({r.id for r in existing.rooms} if existing else set())):
                        raise ValueError("预览对象已变化，请重新发起操作")
                    operation["origin"]="assistant_confirmed"
                elif request.target_type=="source":
                    target=next((e for e in scene["entities"] if e["id"]==request.target_id),None)
                    if target is None:
                        raise ValueError("底图对象不存在或已经抹除")
                    selected_handles.add(target["source_handle"])
                elif request.target_type=="remnant":
                    remnants=[item for item in guides["remnants"] if item["id"]==request.target_id]
                elif selection is not None and request.include_source:
                    visible_layers={v["name"] for v in scene["layers"] if v["visible"]}
                    frame=selection.buffer(1e-6)
                    remnants=[item for item in guides["remnants"] if frame.covers(shape(item["geometry"]))]
                    for handle,group in groups.items():
                        if not any(e["layer"] in visible_layers for e in group):
                            continue
                        coordinates=[p for e in group for p in e.get("points",[e["position"]] if "position" in e else [])]
                        if not coordinates:
                            continue
                        xs=[p[0] for p in coordinates]
                        ys=[p[1] for p in coordinates]
                        bounds=box(min(xs)-1e-8,min(ys)-1e-8,max(xs)+1e-8,max(ys)+1e-8)
                        tip=guides["tips"].get(handle)
                        if frame.covers(bounds) or (tip is not None and frame.covers(Point(tip))):
                            selected_handles.add(handle)
                if not deleted_areas and not removed_rooms and not selected_handles and not removed_exits and not remnants:
                    raise ValueError("框内没有完整对象，请点选线条或将整个图块框入")
                if len(selected_handles)>1000:
                    raise ValueError("一次最多抹除1000个底图对象，请缩小框选范围")
                if selected_handles or remnants:
                    edited_base=erase_sources(floor,scene,value,selected_handles,operation,remnants)
                if remnants:
                    operation["filled_remnants"]=[item["geometry"] for item in remnants]
                operation.update(public_ids=deleted_areas,room_ids=sorted(removed_rooms),exit_ids=removed_exits,
                                 source_handles=sorted(selected_handles))
            else:
                raise ValueError("不支持的编辑操作")
            provenance["original_public"]=mapping(original_public)
            provenance["public_areas"]=areas
            provenance["drawing_edits"]=(provenance.get("drawing_edits",[])+[operation])[-100:]
            value["public"]=mapping(unary_union([original_public]+[shape(a["geometry"]) for a in areas]))
            updated=self.projects._portable_floor(value,project,revision,edited_base=edited_base)
            restored_findings=None
            if existing is None and request.action=="remove_exit":
                # 移除误标出口后，可以恢复当前约束下仍合法的最近方案；不恢复冲突几何。
                for state in reversed(project.get("edit_history",[])):
                    candidate_id=state.get("latest_result_id")
                    if not candidate_id:
                        continue
                    previous=read_json(self.repo.result_dir(project_id,candidate_id)/"report.json")
                    previous_floor=Floor.read(self.repo.floor_path(project_id,previous["revision_id"]))
                    if previous_floor.source!=updated.source:
                        continue
                    candidate=Layout.from_dict(previous["layout"])
                    if validate(updated,candidate)["passed"]:
                        existing,report=candidate,previous
                        restored_findings=deepcopy(state.get("findings",[]))
                        break
            self.projects._write_revision(project,revision,updated,scene)
            history=project.get("edit_history",[])+[{k:deepcopy(project.get(k)) for k in STATE_FIELDS}]
            project.update(revision_id=revision,latest_result_id=None,has_layout=False,reference=False,
                           edit_history=history[-30:],can_undo=True,known_exits=len(updated.exits))
            if restored_findings is not None:
                project["findings"]=restored_findings
            if existing:
                rooms=[r for r in existing.rooms if r.id not in removed_rooms and r.envelope.intersection(updated.public).area<1e-7]
                retained=Layout(rooms,existing.corridor,existing.centerlines,existing.diagnostics)
                check=validate(updated,retained)
                if check["passed"]:
                    ident=new_id()
                    destination=self.repo.result_dir(project_id,ident,create=True)
                    adapted=dict(status="completed",engine="人工编辑后独立复核",case_digest=updated.digest,
                                 revision_id=revision,project_id=project_id,reference=False,layout=retained.to_dict(),
                                 metrics=metrics(updated,retained),validation=check,rules=value["rules"],
                                 budget_seconds=0,elapsed_seconds=0,cache=False,manual_edit=operation,
                                 layout_origin_core_source_sha256=report.get("core_source_sha256") or report.get("layout_origin_core_source_sha256"),
                                 total_solver_budget_seconds=report.get("total_solver_budget_seconds",report["budget_seconds"]),
                                 total_solver_elapsed_seconds=report.get("total_solver_elapsed_seconds",report["elapsed_seconds"]))
                    atomic_json(destination/"report.json",adapted)
                    if confirmed_selection and history[-1]["latest_result_id"]:
                        remeasure_marks(self.repo,project_id,history[-1]["latest_result_id"],ident,
                                        updated,retained,resolve_gains=False)
                    project.update(latest_result_id=ident,has_layout=True)
                else:
                    project["findings"]=["新增出口尚未接入原走廊，请重新生成；可撤销本次标记恢复原方案"
                                         if request.action=="mark_exit" else
                                         "编辑后原方案与公区或通路约束冲突，请重新生成；可撤销本次编辑恢复原方案"]
            self.repo.save_project(project)
        return project
