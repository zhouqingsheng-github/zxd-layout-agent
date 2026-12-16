"""当前项目专属工具目录；模型只给参数，几何与求解由确定性服务执行。"""

from dataclasses import asdict
import math

from layout_core.desks import desks_for
from layout_core.model import Floor, Layout
from layout_core.symbols import desk_symbol
from layout_core.reference import SINGLE_SIZES, measure
from layout_core.refinement import column_zones, pockets
from layout_core.validation import metrics, validate
from .contracts import DrawingEditDTO, JobDTO, JobVO
from .canvas_actions import KINDS, LABELS, inspect_source, prepare
from .room_merge import merge_variants
from .storage import now, read_json


def function(name, description, properties=None, required=None):
    return dict(type="function",function=dict(name=name,description=description,
                parameters=dict(type="object",properties=properties or {},required=required or [],
                                additionalProperties=False)))


class ChatTools:
    def __init__(self, projects, jobs, editor):
        self.projects=projects
        self.repo=projects.repo
        self.jobs=jobs
        self.editor=editor
        self.writes={"start_layout","cancel_layout","draw_public_area","erase_object","undo_edit","prepare_canvas"}
        number=dict(type="number")
        rectangle=dict(type="array",minItems=4,maxItems=4,items=number,description="米制矩形 [左,下,右,上]")
        categories=dict(type="array",items=dict(type="string",enum=list(LABELS)))
        merge_fields=dict(room_ids=dict(type="array",minItems=2,maxItems=3,items=dict(type="string")),
                          keep_id=dict(type="string"),beds=dict(type="integer",minimum=1,maximum=3))
        self.tools=[
            function("get_project","读取当前图纸版本、真实布局统计、排房约束、保护范围及消防待验证项"),
            function("inspect_canvas","按范围查找可独立清理的底图对象和残面，返回真实 ID、图层、范围和分类数量。默认只查辅助图元。",
                     dict(bounds=rectangle,categories=categories)),
            function("inspect_room_merge","只读试算合并两到三间相邻生成房，返回实测净面积及合并前后总床位、通路复核结果。",
                     merge_fields,["room_ids"]),
            function("prepare_canvas","生成待用户确认的清理、抹除、绘制、标记、合并或拆改预览。合并生成房用 merge_rooms 和 room_ids，不要拆墙或先删房。demolish 仅用于原始底图隔墙。",
                     dict(action=dict(type="string",enum=["merge_rooms","clean","draw","add_mark","remove_mark","erase_room","erase_rooms","erase_public","demolish","mark_exit","remove_exit","undo"]),
                          **merge_fields,
                          bounds=rectangle, mark_number=dict(type="integer",minimum=1),
                          point=dict(type="array",minItems=2,maxItems=2,items=number),
                          kind=dict(type="string",enum=list(KINDS)), categories=categories,
                          target_id=dict(type="string",description="已查到的底图对象、客房或出口编号")),
                     ["action"]),
            function("inspect_unused_regions","检查已扣除结构、房间和走廊后的真实剩余区域；面积不代表可新增床位",
                     dict(min_area_m2=dict(type="number",minimum=0),limit=dict(type="integer",minimum=1,maximum=20))),
            function("inspect_rooms","列出真实房间摘要；提供房号时读取该房间净空间、房界、房门和床实体的精确米制几何，附当前版本与结果来源",
                     dict(room_id=dict(type="string",minLength=1,maxLength=120))),
            function("verify_layout","对当前完整方案执行独立几何校验；不能据此宣称消防通过"),
            function("inspect_layout_strategy","分析增床、包柱与通路重排。读取当前方案的搜索核心区、柱位、最近房间与走廊距离，返回本版可优先搜索的 focus_id"),
            function("start_layout","异步生成或继续优化布局，返回任务标识。任务完成前不能宣称已增床",
                     dict(revision_id=dict(type="string"),mode=dict(type="string",enum=["solve","refine"]),
                          focus_id=dict(type="string",description="可选，仅 refine。原样使用 inspect_layout_strategy 返回的优先区域标识"),
                          seconds=dict(type="number",minimum=20,maximum=600)),["revision_id","mode"]),
            function("get_layout_job","查询当前项目的真实求解进度和完成结果",dict(job_id=dict(type="string")),["job_id"]),
            function("cancel_layout","取消当前项目中受监督的求解任务，保留已有方案",dict(job_id=dict(type="string")),["job_id"]),
            function("draw_public_area","按用户明确范围画大堂、前台、卫生区域或禁区，坐标为米、Y向上；禁区禁止排房和通路穿越，全部支持撤销",
                     dict(revision_id=dict(type="string"),kind=dict(type="string",enum=["lobby","reception","toilet","forbidden"]),
                          polygon=dict(type="array",minItems=3,maxItems=100,items=dict(type="object",properties=dict(x=number,y=number),required=["x","y"],additionalProperties=False))),
                     ["revision_id","kind","polygon"]),
            function("erase_object","按真实ID抹除已画公区或整间生成房，保护对象保持锁定；必须用户明确要求删除",
                     dict(revision_id=dict(type="string"),target_type=dict(type="string",enum=["public","room"]),target_id=dict(type="string")),
                     ["revision_id","target_type","target_id"]),
            function("undo_edit","撤销最近一次画布编辑，恢复其图纸版本及关联方案",dict(revision_id=dict(type="string")),["revision_id"]),
        ]

    def describe(self, read_only=False):
        return [tool for tool in self.tools if not read_only or tool["function"]["name"] not in self.writes]

    @staticmethod
    def job_info(job):
        value=JobVO.model_validate(job).model_dump()
        public={k:value[k] for k in ("id","status","mode","budget_seconds","elapsed_seconds","stage","error")}
        public["queried_at"]=now()
        public["metrics"]={k:value["metrics"][k] for k in ("beds","rooms","net_utilization","leftover_m2")} if value["metrics"] else None
        public["validation"]={k:value["validation"][k] for k in ("passed","fire_review")} if value["validation"] else None
        return public

    def project_info(self, project_id):
        project=self.repo.project(project_id)
        value=dict(id=project_id,name=project["name"],revision_id=project["revision_id"],
                   status=project["status"],findings=project["findings"],known_exits=project["known_exits"],
                   has_layout=project["has_layout"],active_job_id=project["active_job_id"],can_undo=project.get("can_undo",False))
        if project["status"]=="ready":
            floor=Floor.read(self.repo.floor_path(project_id,project["revision_id"]))
            value.update(bounds_m=list(floor.boundary.bounds),unit="m",axis="x_right_y_up",rules=asdict(floor.rules),
                         boundary_m2=floor.boundary.area,available_m2=floor.available.area,
                         erased_source_count=len(floor.provenance.get("source_erasure",{}).get("handles",[])),
                         public_areas=floor.provenance.get("public_areas",[]),exit_markers=floor.exit_markers,
                         approved_demolition=floor.demolition["approved_ids"] if floor.demolition else [],
                         column_policy="房间可包柱，不需拆墙确认。柱体保留并扣除占地，床、门和通道避让。",
                         complete_fire_review=False)
        if project["has_layout"]:
            layout=self.projects.layout(project_id)
            value.update(metrics=layout["metrics"],validation=layout["validation"],reference=layout["reference"],
                         marks=[dict(number=m["number"],bounds=m["bounds"]) for m in layout["waste_marks"]])
        return value

    @staticmethod
    def strategy_info(project, floor, layout):
        # 直接复用求解器收缩后的候选，不能把边角余量算成可布床面积。
        candidates=pockets(floor,layout)
        columns=column_zones(floor)
        def describe(zone, geometry):
            neighbors=sorted((round(r.envelope.distance(geometry),3), r.id, r.count, round(r.net.area,2))
                             for r in layout.rooms)[:4]
            return dict(focus_id=f"{zone}-{project['latest_result_id'][:12]}",
                        bounds_m=[round(n,3) for n in geometry.bounds],
                        corridor_distance_m=round(geometry.distance(layout.corridor),3),
                        nearest_rooms=[dict(id=name,beds=count,net_m2=area,distance_m=dist)
                                       for dist,name,count,area in neighbors])
        zones=[dict(describe(f"P{i}",p),core_m2=round(p.area,3))
               for i,p in enumerate(candidates[:12],1)]
        column_targets=[dict(describe(f"C{i}",p),excluded_m2=round(p.area,3))
                        for i,p in enumerate(columns[:24],1)]
        return dict(revision_id=project["revision_id"],result_id=project["latest_result_id"],
                    metrics=metrics(floor,layout),rules=asdict(floor.rules),
                    sample_sizes_m=SINGLE_SIZES, sample_metrics=measure(floor,layout),
                    candidate_count=len(candidates),zones=zones,
                    column_count=len(columns),columns=column_targets,
                    note="最多列12个搜索核心区、24个柱位。柱体保留，允许房间包柱并在两侧布床。距离为几何间距，不能推定可通行或能增加床位。")

    def execute(self, project_id, name, arguments, read_only=False):
        catalog={t["function"]["name"]:t["function"] for t in self.describe(read_only)}
        if name not in catalog or not isinstance(arguments,dict):
            raise ValueError("工具不存在、未获当前模式授权或参数不是对象")
        definition=catalog[name]
        if set(arguments)-set(definition["parameters"]["properties"]) or any(
                key not in arguments for key in definition["parameters"]["required"]):
            raise ValueError("工具参数字段不符")
        if name=="get_project":
            return self.project_info(project_id)
        if name=="inspect_canvas":
            scene=self.projects.scene(project_id)
            if not scene.get("floor"):
                raise ValueError("尚未识别到楼层范围")
            frames=[arguments["bounds"]] if "bounds" in arguments else []
            items,remnants,counts=inspect_source(self.editor,scene,frames,arguments.get("categories"))
            return dict(counts=counts,objects=[{k:v for k,v in e.items() if k!="handle"} for e in items[:40]],
                        remnants=remnants[:40],revision_id=scene["revision_id"],unit="m")
        if name=="prepare_canvas":
            return prepare(self.editor,project_id,arguments)
        if name=="inspect_room_merge":
            project=self.repo.project(project_id)
            options=merge_variants(self.repo,project,arguments)
            return dict(result_id=project["latest_result_id"],geometry_passed=True,fire_verified=False,
                        options=[{k:v for k,v in option.items() if k not in ("merged_room","merge_digest")} for option in options])
        if name=="inspect_unused_regions":
            minimum=arguments.get("min_area_m2",0)
            limit=arguments.get("limit",8)
            if isinstance(minimum,bool) or not isinstance(minimum,(int,float)) or not math.isfinite(minimum) or minimum<0:
                raise ValueError("最小区域面积无效")
            if not isinstance(limit,int) or isinstance(limit,bool) or not 1<=limit<=20:
                raise ValueError("区域数量须为1至20")
            regions=[r for r in self.projects.unused_regions(project_id) if r["area_m2"]>=minimum]
            return dict(count=len(regions),total_area_m2=sum(r["area_m2"] for r in regions),
                        regions=[{k:v for k,v in r.items() if k!="geometry"} for r in regions[:limit]],
                        note="尚未证明这些区域可直接排房，需与通路和周边房间联合搜索")
        if name in ("inspect_rooms","verify_layout","inspect_layout_strategy"):
            project=self.repo.project(project_id)
            if not project["latest_result_id"]:
                raise ValueError("当前图纸版本尚无完整方案")
            report=read_json(self.repo.result_dir(project_id,project["latest_result_id"])/"report.json")
            floor=Floor.read(self.repo.floor_path(project_id,project["revision_id"]))
            if report["case_digest"]!=floor.digest:
                raise ValueError("结果版本与当前图纸不一致")
            layout=Layout.from_dict(report["layout"])
            if name=="inspect_layout_strategy":
                return self.strategy_info(project,floor,layout)
            if name=="verify_layout":
                return dict(validation=validate(floor,layout),metrics=metrics(floor,layout))
            room_id=arguments.get("room_id")
            if "room_id" in arguments:
                if not isinstance(room_id,str) or not room_id.strip() or len(room_id)>120:
                    raise ValueError("房号须为1至120个字符的非空文本")
                room_id=room_id.strip()
            selected=[r for r in layout.rooms if room_id is None or r.id==room_id]
            if room_id is not None and not selected:
                raise ValueError("当前图纸版本不存在该房号")
            result=[]
            for room in selected:
                geometry=room.to_dict()
                desks=desks_for(room,floor.rules.bed_access)
                value=dict(id=room.id,beds=room.count,bed_layout=room.bed_layout,net_area_m2=room.net.area,
                           desks=len(desks),loft_beds=sum(d.loft for d in desks),
                           bounds=list(room.net.bounds),door=geometry["door"])
                if room_id is not None:
                    value.update(envelope=geometry["envelope"],net=geometry["net"],
                                 bed_entities=[dict(index=i+1,level=room.levels[i],geometry=bed,
                                                    desk=desk_symbol(room.id,i+1,desks[i]) if desks else None)
                                               for i,bed in enumerate(geometry["beds"])])
                result.append(value)
            return dict(rooms=result,unit="m",axis="x_right_y_up",
                        revision_id=project["revision_id"],result_id=project["latest_result_id"],
                        case_digest=floor.digest,detail="geometry" if room_id is not None else "summary",
                        note="床位数依据实际床实体；按房号查询返回精确几何，默认列表仅为摘要。")
        if name=="start_layout":
            request=JobDTO(revision_id=arguments["revision_id"],mode=arguments["mode"],
                           seconds=arguments.get("seconds",120),use_best=arguments["mode"]=="refine")
            if "focus_id" not in arguments:
                return self.job_info(self.jobs.submit(project_id,request))
            if request.mode!="refine":
                raise ValueError("优先区域只能用于已有方案的优化")
            # 核对候选与锁定任务基线必须使用同一版布局。
            with self.repo.lock:
                info=self.execute(project_id,"inspect_layout_strategy",{},True)
                for zone in info["zones"]+info["columns"]:
                    if zone["focus_id"]==arguments["focus_id"]:
                        priority=zone["focus_id"].split("-",1)[0]
                        return self.job_info(self.jobs.submit(project_id,request,priority_zone=priority))
            raise ValueError("优先区域无效或方案已更新，请重新读取当前布局策略")
        if name in ("get_layout_job","cancel_layout"):
            job=self.jobs.read(arguments["job_id"])
            if job["project_id"]!=project_id:
                raise ValueError("不能访问其他项目的任务")
            return self.job_info(self.jobs.cancel(job["id"]) if name=="cancel_layout" else job)
        if name in ("draw_public_area","erase_object","undo_edit"):
            if name=="erase_object" and (arguments.get("target_type") not in ("room","public")
                                        or set(arguments)-{"revision_id","target_type","target_id"}):
                raise ValueError("底图对象请用 inspect_canvas 检查，再用 prepare_canvas 预览清理范围")
            action={"draw_public_area":"draw_public","erase_object":"erase","undo_edit":"undo"}[name]
            self.editor.apply(project_id,DrawingEditDTO(action=action,**arguments))
            return self.project_info(project_id)
        raise ValueError("工具没有可执行实现")
