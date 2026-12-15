"""每条消息在本地选一次模型。模型选择与修改权限分开判断。"""

import re


_STRATEGY = re.compile(
    r"深度分析|深入分析|优化策略|布局策略|空间浪费|瓶颈|最大化|最多能|极限|可行性|"
    r"测算|试排对比|背靠背|双侧走廊|共用走廊|空间利用|利用面积|(?:样例|参考图).{0,12}(?:排房|面积|设计|分析)|"
    r"增床|加床|多排|多放|多塞|多摆|挖潜|房型组合|空间利用潜力|"
    r"包柱|贴柱|绕柱|(?:柱|承重墙).{0,30}(?:床|房间|排房|优化|重排)|(?:优化|重排|房间.{0,6}包).{0,10}柱|"
    r"(?:充分|提高|合理).{0,5}利用.{0,4}空间|"
    r"(?:浪费|闲置).{0,6}(?:面积|空间)|(?:怎么|如何|为什么).{0,10}浪费|"
    r"(?:增加|新增|提升|提高|加到|达到|提高到|扩到|排到|做到|冲到|争取|从\d+.{0,8}到).{0,10}(?:床|间房|利用率)|"
    r"(?:走廊|通路|动线|房型|单双人间|单双间|床位|剩余(?:区|空间)|布局|方案|利用率).{0,16}"
    r"(?:分析|对比|比较|建议|调整|改造|重组|组合|取舍|潜力|值得|如何|怎么|还能|能否|优化空间)|"
    r"(?:分析|评估|比较|对比|设计|规划|重组|调整|改变|缩短|移动|重排).{0,12}"
    r"(?:走廊|通路|动线|房型|布局方案|床位|单双|利用率|空间利用|剩余区域|剩余空间|方案差异)|"
    r"优化.{0,8}(?:走廊|房型|通路|动线|房间组合|利用率)|(?:提高|提升|优化)空间|"
    r"(?:怎么|怎样|如何|能否|能不能|哪些|哪里|还有没有).{0,18}(?:排房|排布|优化|改进|调整|利用|增加|放下|容纳|床)|"
    r"(?:比较|对比|权衡|推演|给出|推荐|分析).{0,12}(?:方案|布局|策略)|"
    r"(?:优化|调整).{0,15}(?:同时|并且|前提下)|layoutstrategy|comparelayouts|morebeds",
    re.IGNORECASE,
)
_QUERY = re.compile(
    r"只(?:读|查|看|分析|评估|讨论|建议|给出?方案)|"
    r"(?:不要|不用|不许|不准|不需要|禁止|先不|别|勿|暂不|无需|不)(?:直接|实际|自动|再|做任何|做|进行)?"
    r"(?:(?:修改|改变|改动|改|变更)(?!(?:变|动)?(?:当前|已有|现有|原有)?(?:约束|规则|限制|尺寸))|"
    r"动图|操作|执行|提交|生成|排房|重排|优化|删除|画图|调整图纸|写入)|"
    r"read.?only|donot(?:change|modify|edit)", re.IGNORECASE,
)
_QUESTION = re.compile(r"能不能|可不可以|能否|是否可以|可否|如何|怎么|怎样|为什么|[吗么][?？]?$")
_EXPLORATORY = re.compile(r"查询|看看|建议|分析|对比|评估|测算|有没有|是否|多少|[?？]")
_STATUS = re.compile(r"(?:任务|上次|最近一次|这次).{0,20}(?:进度|状态|结果|完成|是否增床|有没有增床|增加了几)")
_EXECUTE = re.compile(
    r"确认执行|直接执行|立即执行|按.{0,24}(?:执行|实施|重排|生成|提交|优化)|"
    r"(?:再|然后|并|请|帮我|直接|立即|开始|继续|现在)(?:实际|直接|继续)?(?:提交|执行|启动|生成|优化|重排|排房|绘制|删除|撤销|取消)|"
    r"(?:优化|重排|排房|生成布局|求解)(?:一下|时间)?\d+秒|^执行(?:$|[，。！]|上述|这个|方案)"
)


def route_message(config, text, mode=None, previous_mode=None, *, all_marks=False):
    """手选优先。简单查数、查进度和直接下达常规任务不必额外请求分类模型。"""
    text = re.sub(r"\s+", "", text)
    follow_up = previous_mode == "deep" and re.match(
        r"^(?:按|就按|采用|选|执行|展开|详细说|继续分析|继续推演|那如果|那换|这个方案|第二种)", text
    )
    strategy = bool(follow_up or (_STRATEGY.search(text) and not _STATUS.search(text)))
    mode = mode or config["default_mode"]
    deep = mode == "deep" or (mode == "auto" and (strategy or all_marks))
    if deep and not config["deep_model"]:
        raise ValueError("请先在模型配置中设置深度模型，或选择普通模式")
    selected = dict(config)
    if deep:
        selected.update(model=config["deep_model"], reasoning_effort=config["deep_reasoning_effort"])

    # 只问可行性时，从工具清单和服务端执行入口同时禁用写操作。
    read_only = bool(_QUERY.search(text) or _QUESTION.search(text) or
                     ((strategy or _EXPLORATORY.search(text)) and not _EXECUTE.search(text)))
    return selected, mode, "deep" if deep else "normal", read_only
