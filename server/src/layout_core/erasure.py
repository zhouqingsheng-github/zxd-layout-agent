"""将画布直接选中的对象和旧版已审核的抹除记录应用到导出副本。"""

import re


def apply_erasure(floor, document):
    record=floor.provenance.get("source_erasure")
    if not record or not record.get("handles"):
        return None
    if record.get("source_sha256")!=floor.source["sha256"]:
        raise ValueError("底图抹除记录与源图不一致")
    direct=set(record.get("direct_handles",[])) if record.get("version")==2 else set()
    if not direct and record.get("protected_geometry_unchanged") is not True:
        raise ValueError("底图抹除记录未通过检查")
    handles=record["handles"]
    if len(handles)>10000 or len(set(handles))!=len(handles) or not direct.issubset(handles):
        raise ValueError("底图抹除记录数量或标识异常")
    modelspace=document.modelspace()
    entities=[]
    for handle in handles:
        if not isinstance(handle,str) or not re.fullmatch(r"[0-9A-Fa-f]+",handle):
            raise ValueError("底图抹除标识无效")
        entity=document.entitydb.get(handle)
        if entity is None or entity.dxf.owner!=modelspace.layout_key:
            raise ValueError("底图抹除对象不存在或不属于模型空间顶层")
        if handle not in direct and re.search(r"COLUMN|柱|STAIR|楼梯|电梯|剪力|承重|SHAFT|竖井|BOUNDARY|边界",entity.dxf.layer,re.I):
            raise ValueError("缺少画布中直接选中该对象的抹除记录")
        entities.append(entity)
    for entity in entities:
        modelspace.delete_entity(entity)
    result=dict(erased_source_entities=len(handles),source_handles=handles)
    if direct:
        result["direct_handles"]=sorted(direct)
    else:
        result["protected_geometry_unchanged"]=True
    return result
