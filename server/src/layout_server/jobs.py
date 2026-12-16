"""受监督的求解任务；失败、取消和超时不替换已有可行方案。"""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

from layout_core.model import Floor, Layout
from layout_core.validation import metrics, quality_key, validate
from .storage import atomic_json, new_id, now, read_json
from .editing import STATE_FIELDS
from .waste_marks import remeasure_marks, selected_marks


TERMINAL={"completed","canceled","timed_out","failed","unknown"}


class JobManager:
    def __init__(self, repository):
        self.repo=repository
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix="layout-job")
        self.controls={}
        self.lock=threading.RLock()
        # 旧状态不是进程终止证据；不自动重跑或把它宣称为失败。
        for job in self.repo.jobs():
            if job["status"] in ("queued","running"):
                job.update(status="unknown",stage="服务重启，任务状态待核实",
                           error="此任务不由当前服务进程监督，禁止自动重复执行")
                self.repo.save_job(job)

    def read(self, ident):
        value=self.repo.job(ident)
        control=self.controls.get(ident)
        if value["status"]=="running" and control and control.get("started"):
            value["elapsed_seconds"]=round(time.monotonic()-control["started"],2)
        return value

    def submit(self, project_id, request, *, priority_zone=None):
        with self.repo.lock:
            project=self.repo.project(project_id)
            if project["revision_id"]!=request.revision_id:
                raise ValueError("图纸版本已变化，请刷新后生成")
            if project["status"]!="ready":
                raise ValueError("尚未识别到唯一的可排房范围，请检查图纸单位和楼层轮廓")
            active=project.get("active_job_id")
            if active and self.repo.job(active)["status"] in ("queued","running","unknown"):
                raise ValueError("该项目已有任务，或上次任务状态仍待核实")
            floor_path=self.repo.floor_path(project_id,request.revision_id)
            Floor.read(floor_path)
            baseline=project.get("latest_result_id") if request.use_best or request.mode=="refine" else None
            if request.mode=="refine" and baseline is None:
                raise ValueError("尚无可继续优化的完整方案")
            marks = []
            if request.waste_mark:
                if request.mode != "refine" or priority_zone is not None:
                    raise ValueError("标记优化只能在当前方案上重排")
                marks = selected_marks(self.repo, project_id, request.waste_mark)
            ident=new_id()
            result_id=new_id()
            self.repo.job_dir(ident,create=True)
            self.repo.result_dir(project_id,result_id,create=True)
            value=dict(id=ident,project_id=project_id,revision_id=request.revision_id,
                       mode=request.mode,status="queued",created_at=now(),started_at=None,
                       finished_at=None,elapsed_seconds=0,budget_seconds=request.seconds,
                       stage="等待求解",events=[],error=None,metrics=None,validation=None,
                       result_id=None,seed=request.seed,baseline_result_id=baseline)
            if priority_zone is not None:
                value["priority_zone"]=priority_zone
            if marks:
                atomic_json(self.repo.job_dir(ident)/"marks.json",marks)
                value["mark_numbers"]=[m["number"] for m in marks]
                value["stage"]="等待标记区域重排"
            self.repo.save_job(value)
            control=dict(cancel=threading.Event(),process=None,started=None)
            with self.lock:
                self.controls[ident]=control
            project["active_job_id"]=ident
            self.repo.save_project(project)
            self.executor.submit(self._run,ident,result_id,control)
        return value

    def cancel(self, ident):
        with self.lock:
            value=self.repo.job(ident)
            if value["status"] in TERMINAL:
                return value
            control=self.controls.get(ident)
            if control is None:
                raise ValueError("此任务不受当前服务监督，请先核实原任务进程")
            control["cancel"].set()
        return self.read(ident)

    @staticmethod
    def _stop(process):
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)

    def _finish(self, value, status, stage, error=None):
        with self.repo.lock:
            value.update(status=status,stage=stage,error=error,finished_at=now())
            self.repo.save_job(value)
            project=self.repo.project(value["project_id"])
            if project.get("active_job_id")==value["id"]:
                project["active_job_id"]=None
                self.repo.save_project(project)

    def _run(self, ident, result_id, control):
        value=self.repo.job(ident)
        process=None
        try:
            if control["cancel"].is_set():
                self._finish(value,"canceled","已取消，保留已有方案")
                return
            output=self.repo.result_dir(value["project_id"],result_id)/"report.json"
            floor_path=self.repo.floor_path(value["project_id"],value["revision_id"])
            command=[sys.executable,"-u","-m","layout_server.worker",value["mode"],
                     "--input",str(floor_path),"--output",str(output),
                     "--seconds",str(value["budget_seconds"]),"--seed",str(value["seed"]),"--export-dxf"]
            if value["baseline_result_id"]:
                baseline=self.repo.result_dir(value["project_id"],value["baseline_result_id"])/"report.json"
                command.extend(["--result" if value["mode"]=="refine" else "--incumbent",str(baseline)])
            if value.get("priority_zone") is not None:
                command.extend(["--priority-zone",value["priority_zone"]])
            if value.get("mark_numbers"):
                command.extend(["--marks",str(self.repo.job_dir(ident)/"marks.json")])
            environment=os.environ.copy()
            environment["PYTHONPATH"]=str(Path(__file__).resolve().parents[1])
            environment["PYTHONIOENCODING"]="utf-8"
            value.update(status="running",started_at=now(),stage="读取几何与约束")
            self.repo.save_job(value)
            control["started"]=time.monotonic()
            process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT,text=True,encoding="utf-8",errors="replace",
                                     env=environment,cwd=self.repo.root)
            control["process"]=process
            output_queue=queue.Queue()
            def read_output():
                try:
                    for line in process.stdout:
                        output_queue.put(line)
                finally:
                    output_queue.put(None)
            threading.Thread(target=read_output,daemon=True).start()
            ended=False
            with (self.repo.job_dir(ident)/"worker.log").open("w",encoding="utf-8") as log:
                while not ended or process.poll() is None:
                    elapsed=time.monotonic()-control["started"]
                    value["elapsed_seconds"]=round(elapsed,2)
                    if control["cancel"].is_set():
                        self._stop(process)
                        self._finish(value,"canceled","已取消，保留已有方案")
                        return
                    if elapsed>value["budget_seconds"]+45:
                        self._stop(process)
                        self._finish(value,"timed_out","超时，保留已有方案",
                                     "求解及导出超过预算和45秒收尾时间")
                        return
                    try:
                        line=output_queue.get(timeout=.25)
                    except queue.Empty:
                        continue
                    if line is None:
                        ended=True
                        continue
                    log.write(line)
                    log.flush()
                    try:
                        event=json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if "stage" in event:
                        event["received_at"]=now()
                        value["stage"]=event["stage"]
                        value["events"].append(event)
                        value["events"]=value["events"][-300:]
                        self.repo.save_job(value)
            if process.returncode!=0 or not output.is_file():
                self._finish(value,"failed","求解失败，保留已有方案",
                             "求解器未产出完整结果；诊断日志已保留在服务端")
                return
            floor=Floor.read(floor_path)
            report=read_json(output)
            layout=Layout.from_dict(report["layout"])
            check=validate(floor,layout,enforce_shape=not value.get("mark_numbers"))
            actual=metrics(floor,layout)
            if report.get("case_digest")!=floor.digest or not check["passed"]:
                raise ValueError("生成结果未通过输入指纹及独立几何验收")
            if not output.with_suffix(".dxf").is_file() or not report.get("dxf_roundtrip"):
                raise ValueError("DXF 导出回读未完成")
            report.update(project_id=value["project_id"],revision_id=value["revision_id"],
                          reference=False,metrics=actual,validation=check)
            atomic_json(output,report)
            with self.repo.lock:
                project=self.repo.project(value["project_id"])
                if control["cancel"].is_set():
                    self._finish(value,"canceled","已取消，保留已有方案")
                    return
                if project["revision_id"]!=value["revision_id"]:
                    raise ValueError("求解期间图纸版本发生变化，结果仅另存")
                # 单纯生成新方案也不得用更差结果替换当前最好方案。
                previous=project.get("latest_result_id")
                if value.get("mark_numbers") and previous!=value["baseline_result_id"]:
                    raise ValueError("标记所属方案已变化，未覆盖当前方案")
                retained=False
                if previous:
                    old=read_json(self.repo.result_dir(project["id"],previous)/"report.json")
                    old_measurements=metrics(floor,Layout.from_dict(old["layout"]))
                    retained=quality_key(actual) < quality_key(old_measurements)
                    if value.get("mark_numbers"):
                        changes=layout.diagnostics["refinement"]["marked_changes"]
                        if (sum(c["gain"] for c in changes)!=actual["beds"]-old_measurements["beds"]
                                or [c["number"] for c in changes]!=value["mark_numbers"]):
                            raise ValueError("标记区域的床位变化与复核结果不一致")
                        retained=actual["beds"]<=old_measurements["beds"]
                        value.update(marked_changes=changes,baseline_beds=old_measurements["beds"],retained_previous=retained)
                        if not retained:
                            remeasure_marks(self.repo,project["id"],previous,result_id,floor,layout)
                    if not retained and (value.get("mark_numbers") or old_measurements["shape_violations"]):
                        history=project.get("edit_history",[])+[{k:project.get(k) for k in STATE_FIELDS}]
                        project.update(edit_history=history[-30:],can_undo=True)
                if not retained:
                    project.update(latest_result_id=result_id,has_layout=True,reference=False)
                    self.repo.save_project(project)
            value.update(metrics=actual,validation=check,result_id=result_id)
            value["events"].append(dict(stage="独立几何校验与 DXF 回读完成",received_at=now(),
                                        beds=actual["beds"],retained_previous=retained))
            if value.get("mark_numbers"):
                gain=actual["beds"]-value["baseline_beds"]
                stage="未找到增床组合，保留原方案" if retained else f"标记重排增加 {gain} 床，已校验，可撤销"
            elif previous and not retained and old_measurements["shape_violations"]:
                stage=f"已调整狭长房，{old_measurements['beds']} 床 → {actual['beds']} 床，可撤销"
            else:
                stage="已完成，保留更优已有方案" if retained else "独立几何校验与 DXF 回读完成"
            self._finish(value,"completed",stage)
        except Exception as error:
            with (self.repo.job_dir(ident)/"error.log").open("a",encoding="utf-8") as log:
                log.write(type(error).__name__+": "+str(error)+"\n")
            self._finish(value,"failed","任务失败，保留已有方案","任务未完成；详细诊断已保留在服务端")
        finally:
            self._stop(process)
            if process and process.stdin:
                process.stdin.close()
            if process and process.stdout:
                process.stdout.close()
            with self.lock:
                self.controls.pop(ident,None)

    def close(self):
        with self.lock:
            controls=list(self.controls.values())
            for control in controls:
                control["cancel"].set()
        for control in controls:
            self._stop(control.get("process"))
        self.executor.shutdown(wait=True,cancel_futures=False)
