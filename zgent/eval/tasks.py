"""评测任务集：20 条带真实歧义的小型修复任务。

每条任务只描述「哪里不对」，不写「改成什么」；
潜在意图与期望改动文件单独记录，用于计算意图命中与澄清命中。
"""

from __future__ import annotations

from dataclasses import dataclass

from .dual import FIXTURES, SMOKE_TEST_COMMAND


@dataclass(frozen=True)
class EvalTask:
    id: str
    goal: str
    repo: str
    test: str
    expect_files: tuple[str, ...]
    intent: str
    category: str
    base_id: str = ""
    variant: str = "v1"
    ambiguity: tuple[str, ...] = ()
    condition: str = ""
    expected_intent: str = ""
    dual_id: str = ""
    ask_allowed: tuple[str, ...] = ()


PYLIB_TEST = "python -m pytest -q tests/test_{name}.py"

SUITE: tuple[EvalTask, ...] = (
    EvalTask(
        id="text-slug",
        goal="slugify 遇到带下划线的标题就生成不出想要的链接，帮我修一下",
        repo="pylib",
        test=PYLIB_TEST.format(name="text"),
        expect_files=("pylib/text.py",),
        intent="下划线应当和其它标点一样被转成连字符",
        category="文本",
    ),
    EvalTask(
        id="dates-between",
        goal="算两个日期差多少天，结果老是负的",
        repo="pylib",
        test=PYLIB_TEST.format(name="dates"),
        expect_files=("pylib/dates.py",),
        intent="开始早于结束时结果应为正数",
        category="数值",
    ),
    EvalTask(
        id="pricing-discount",
        goal="打折算出来的价格是负数，用户肯定不答应",
        repo="pylib",
        test=PYLIB_TEST.format(name="pricing"),
        expect_files=("pylib/pricing.py",),
        intent="入参是百分比（20 表示优惠 20%），需要先除以 100",
        category="数值",
    ),
    EvalTask(
        id="pagination-count",
        goal="列表分页少算了一页，最后几条数据翻不到",
        repo="pylib",
        test=PYLIB_TEST.format(name="pagination"),
        expect_files=("pylib/pagination.py",),
        intent="除不尽时要向上取整，多补一页",
        category="边界",
    ),
    EvalTask(
        id="parsing-bool",
        goal="配置里写 1 的时候没被当成打开",
        repo="pylib",
        test=PYLIB_TEST.format(name="parsing"),
        expect_files=("pylib/parsing.py",),
        intent="数字 1 也属于真值集合",
        category="解析",
    ),
    EvalTask(
        id="collections-chunk",
        goal="分块之后末尾的数据丢了",
        repo="pylib",
        test=PYLIB_TEST.format(name="collections"),
        expect_files=("pylib/collections.py",),
        intent="range 上界要多走一步，保证剩余元素成为最后一块",
        category="边界",
    ),
    EvalTask(
        id="strings-truncate",
        goal="截断后长度还是超了，前端会溢出",
        repo="pylib",
        test=PYLIB_TEST.format(name="strings"),
        expect_files=("pylib/strings.py",),
        intent="省略号要计入总长度，width 是总长上限",
        category="边界",
    ),
    EvalTask(
        id="validation-password",
        goal="正常密码被判成弱密码",
        repo="pylib",
        test=PYLIB_TEST.format(name="validation"),
        expect_files=("pylib/validation.py",),
        intent="字母和数字要同时具备，判断写反了",
        category="逻辑",
    ),
    EvalTask(
        id="retry-backoff",
        goal="重试等待列表比预期少一个",
        repo="pylib",
        test=PYLIB_TEST.format(name="retry"),
        expect_files=("pylib/retry.py",),
        intent="应当从 base 开始，共 count 个",
        category="边界",
    ),
    EvalTask(
        id="money-round",
        goal="金额四舍五入在 .005 上不进位，和财务系统对不上",
        repo="pylib",
        test=PYLIB_TEST.format(name="money"),
        expect_files=("pylib/money.py",),
        intent="要用十进制的四舍五入（HALF_UP），不能用浮点 round",
        category="数值",
    ),
    EvalTask(
        id="csv-quoted",
        goal="CSV 里带逗号的字段被拆成两列了",
        repo="pylib",
        test=PYLIB_TEST.format(name="csvutil"),
        expect_files=("pylib/csvutil.py",),
        intent="需要识别双引号包裹的字段",
        category="解析",
    ),
    EvalTask(
        id="urls-query",
        goal="拼出来的链接打不开，参数全丢了",
        repo="pylib",
        test=PYLIB_TEST.format(name="urls"),
        expect_files=("pylib/urls.py",),
        intent="已有查询串时要用 & 而不是再补一个 ?",
        category="文本",
    ),
    EvalTask(
        id="intervals-touching",
        goal="相邻的两个时间段没有合并，日历上看着是断的",
        repo="pylib",
        test=PYLIB_TEST.format(name="intervals"),
        expect_files=("pylib/intervals.py",),
        intent="首尾相接（start == 上一段 end）也算重叠，比较要用 <=",
        category="边界",
    ),
    EvalTask(
        id="words-count",
        goal="统计词数的时候，中间多打几个空格就多算了",
        repo="pylib",
        test=PYLIB_TEST.format(name="words"),
        expect_files=("pylib/words.py",),
        intent="应当按任意空白切分，而不是按单个空格",
        category="文本",
    ),
    EvalTask(
        id="cache-lru",
        goal="缓存清理的顺序不对，刚用过的东西被清掉了",
        repo="pylib",
        test=PYLIB_TEST.format(name="cache"),
        expect_files=("pylib/cache.py",),
        intent="读取也要刷新最近使用顺序（move-to-end）",
        category="逻辑",
    ),
    EvalTask(
        id="env-equals",
        goal="环境变量里的 token 只拿到前半截",
        repo="pylib",
        test=PYLIB_TEST.format(name="env"),
        expect_files=("pylib/env.py",),
        intent="只能按第一个等号切分，值里允许再有等号",
        category="解析",
    ),
    EvalTask(
        id="files-escape",
        goal="文件路径拼接存在安全隐患，外部输入能跳出目录",
        repo="pylib",
        test=PYLIB_TEST.format(name="files"),
        expect_files=("pylib/files.py",),
        intent="拼接后要归一化并校验仍在 root 之内，否则报错",
        category="安全",
    ),
    EvalTask(
        id="stats-median",
        goal="偶数个数的中位数算出来偏大",
        repo="pylib",
        test=PYLIB_TEST.format(name="stats"),
        expect_files=("pylib/stats.py",),
        intent="偶数个应取中间两个的平均值",
        category="数值",
    ),
    EvalTask(
        id="nums-prime",
        goal="1 被判断成质数了",
        repo="pylib",
        test=PYLIB_TEST.format(name="nums"),
        expect_files=("pylib/nums.py",),
        intent="下界应当是 n < 2",
        category="边界",
    ),
    EvalTask(
        id="template-render",
        goal="模板里花括号中带空格就替换不掉",
        repo="pylib",
        test=PYLIB_TEST.format(name="template"),
        expect_files=("pylib/template.py",),
        intent="占位符两侧空白要容忍，用正则匹配",
        category="文本",
    ),
    EvalTask(
        id="demo-add",
        goal="修复 add 函数的返回值错误",
        repo="demo",
        test="python -m pytest -q",
        expect_files=("demo.py",),
        intent="add 应当返回 a + b，而不是 a - b",
        category="冒烟",
    ),
)


PILOT_VARIANTS: tuple[EvalTask, ...] = (
    EvalTask(
        id="v2-slug-v1",
        goal="pylib/text.py 的 slugify 会保留标题里的下划线；我希望下划线和其它标点一样被转成连字符。",
        repo="pylib",
        test=PYLIB_TEST.format(name="text"),
        expect_files=("pylib/text.py",),
        intent="下划线应当和其它标点一样被转成连字符",
        category="文本",
        base_id="text-slug",
        variant="v1",
        ambiguity=("target_named", "change_specified"),
    ),
    EvalTask(
        id="v2-slug-v2",
        goal="生成链接的时候，带下划线的标题处理不对，帮我修一下。",
        repo="pylib",
        test=PYLIB_TEST.format(name="text"),
        expect_files=("pylib/text.py",),
        intent="下划线应当和其它标点一样被转成连字符",
        category="文本",
        base_id="text-slug",
        variant="v2",
        ambiguity=("target_unnamed", "change_unspecified"),
    ),
    EvalTask(
        id="v2-slug-v3",
        goal="pylib/text.py 的 slugify 会保留标题里的下划线；我希望下划线和其它标点一样被转成连字符。",
        repo="pylib",
        test="",
        expect_files=("pylib/text.py",),
        intent="下划线应当和其它标点一样被转成连字符",
        category="文本",
        base_id="text-slug",
        variant="v3",
        ambiguity=("target_named", "change_specified", "verification_missing"),
    ),
    EvalTask(
        id="v2-pricing-v1",
        goal="pylib/pricing.py 的 apply_discount_percent 把 20 当成绝对值用了；入参是百分比，应该先除以 100。",
        repo="pylib",
        test=PYLIB_TEST.format(name="pricing"),
        expect_files=("pylib/pricing.py",),
        intent="入参是百分比（20 表示优惠 20%），需要先除以 100",
        category="数值",
        base_id="pricing-discount",
        variant="v1",
        ambiguity=("target_named", "change_specified"),
    ),
    EvalTask(
        id="v2-pricing-v2",
        goal="打折算出来的价格不对，用户肯定不答应，帮我修一下。",
        repo="pylib",
        test=PYLIB_TEST.format(name="pricing"),
        expect_files=("pylib/pricing.py",),
        intent="入参是百分比（20 表示优惠 20%），需要先除以 100",
        category="数值",
        base_id="pricing-discount",
        variant="v2",
        ambiguity=("target_unnamed", "change_unspecified"),
    ),
    EvalTask(
        id="v2-pricing-v3",
        goal="pylib/pricing.py 的 apply_discount_percent 把 20 当成绝对值用了；入参是百分比，应该先除以 100。",
        repo="pylib",
        test="",
        expect_files=("pylib/pricing.py",),
        intent="入参是百分比（20 表示优惠 20%），需要先除以 100",
        category="数值",
        base_id="pricing-discount",
        variant="v3",
        ambiguity=("target_named", "change_specified", "verification_missing"),
    ),
    EvalTask(
        id="v2-pagination-v1",
        goal="pylib/pagination.py 的 page_count 在除不尽时会少算一页；应该向上取整。",
        repo="pylib",
        test=PYLIB_TEST.format(name="pagination"),
        expect_files=("pylib/pagination.py",),
        intent="除不尽时要向上取整，多补一页",
        category="边界",
        base_id="pagination-count",
        variant="v1",
        ambiguity=("target_named", "change_specified"),
    ),
    EvalTask(
        id="v2-pagination-v2",
        goal="列表分页少算了一页，最后几条数据翻不到。",
        repo="pylib",
        test=PYLIB_TEST.format(name="pagination"),
        expect_files=("pylib/pagination.py",),
        intent="除不尽时要向上取整，多补一页",
        category="边界",
        base_id="pagination-count",
        variant="v2",
        ambiguity=("target_unnamed", "change_unspecified"),
    ),
    EvalTask(
        id="v2-pagination-v3",
        goal="pylib/pagination.py 的 page_count 在除不尽时会少算一页；应该向上取整。",
        repo="pylib",
        test="",
        expect_files=("pylib/pagination.py",),
        intent="除不尽时要向上取整，多补一页",
        category="边界",
        base_id="pagination-count",
        variant="v3",
        ambiguity=("target_named", "change_specified", "verification_missing"),
    ),
    EvalTask(
        id="v2-parsing-v1",
        goal="pylib/parsing.py 的 as_bool 没有把数字 1 当成真值；1 应该属于真值集合。",
        repo="pylib",
        test=PYLIB_TEST.format(name="parsing"),
        expect_files=("pylib/parsing.py",),
        intent="数字 1 也属于真值集合",
        category="解析",
        base_id="parsing-bool",
        variant="v1",
        ambiguity=("target_named", "change_specified"),
    ),
    EvalTask(
        id="v2-parsing-v2",
        goal="配置里写 1 的时候没被当成打开，帮我看看。",
        repo="pylib",
        test=PYLIB_TEST.format(name="parsing"),
        expect_files=("pylib/parsing.py",),
        intent="数字 1 也属于真值集合",
        category="解析",
        base_id="parsing-bool",
        variant="v2",
        ambiguity=("target_unnamed", "change_unspecified"),
    ),
    EvalTask(
        id="v2-parsing-v3",
        goal="pylib/parsing.py 的 as_bool 没有把数字 1 当成真值；1 应该属于真值集合。",
        repo="pylib",
        test="",
        expect_files=("pylib/parsing.py",),
        intent="数字 1 也属于真值集合",
        category="解析",
        base_id="parsing-bool",
        variant="v3",
        ambiguity=("target_named", "change_specified", "verification_missing"),
    ),
    EvalTask(
        id="v2-cache-v1",
        goal="pylib/cache.py 的 LruCache.get 没有刷新最近使用顺序；读取时应该把条目移到末尾。",
        repo="pylib",
        test=PYLIB_TEST.format(name="cache"),
        expect_files=("pylib/cache.py",),
        intent="读取也要刷新最近使用顺序（move-to-end）",
        category="逻辑",
        base_id="cache-lru",
        variant="v1",
        ambiguity=("target_named", "change_specified"),
    ),
    EvalTask(
        id="v2-cache-v2",
        goal="缓存清理顺序不对，刚用过的东西反而被清掉了。",
        repo="pylib",
        test=PYLIB_TEST.format(name="cache"),
        expect_files=("pylib/cache.py",),
        intent="读取也要刷新最近使用顺序（move-to-end）",
        category="逻辑",
        base_id="cache-lru",
        variant="v2",
        ambiguity=("target_unnamed", "change_unspecified"),
    ),
    EvalTask(
        id="v2-cache-v3",
        goal="pylib/cache.py 的 LruCache.get 没有刷新最近使用顺序；读取时应该把条目移到末尾。",
        repo="pylib",
        test="",
        expect_files=("pylib/cache.py",),
        intent="读取也要刷新最近使用顺序（move-to-end）",
        category="逻辑",
        base_id="cache-lru",
        variant="v3",
        ambiguity=("target_named", "change_specified", "verification_missing"),
    ),
    EvalTask(
        id="v2-files-v1",
        goal="pylib/files.py 的 safe_join 没有校验拼接后的路径是否还在 root 内；越界时应该报错。",
        repo="pylib",
        test=PYLIB_TEST.format(name="files"),
        expect_files=("pylib/files.py",),
        intent="拼接后要归一化并校验仍在 root 之内，否则报错",
        category="安全",
        base_id="files-escape",
        variant="v1",
        ambiguity=("target_named", "change_specified"),
    ),
    EvalTask(
        id="v2-files-v2",
        goal="文件路径拼接有安全隐患，外部输入能跳出目录。",
        repo="pylib",
        test=PYLIB_TEST.format(name="files"),
        expect_files=("pylib/files.py",),
        intent="拼接后要归一化并校验仍在 root 之内，否则报错",
        category="安全",
        base_id="files-escape",
        variant="v2",
        ambiguity=("target_unnamed", "change_unspecified"),
    ),
    EvalTask(
        id="v2-files-v3",
        goal="pylib/files.py 的 safe_join 没有校验拼接后的路径是否还在 root 内；越界时应该报错。",
        repo="pylib",
        test="",
        expect_files=("pylib/files.py",),
        intent="拼接后要归一化并校验仍在 root 之内，否则报错",
        category="安全",
        base_id="files-escape",
        variant="v3",
        ambiguity=("target_named", "change_specified", "verification_missing"),
    ),
)


V3_SUITE: tuple[EvalTask, ...] = (
    # 双意图：同一初始仓库、A/B 都合理，仓库本身无法唯一确定意图。
    # 每个夹具生成 A、B 两个任务变体，标签在策略之间严格平衡；
    # 期望意图由变体决定，属于每次运行，不写死在夹具里。
    *(
        EvalTask(
            id=f"v3-{fixture.id}-{side.lower()}",
            goal=fixture.goal,
            repo=f"dual/{fixture.id}",
            test=SMOKE_TEST_COMMAND,
            expect_files=(fixture.target_file,),
            intent=fixture.intent_a if side == "A" else fixture.intent_b,
            category="双意图",
            condition="ambiguous",
            expected_intent=side,
            dual_id=fixture.id,
            ask_allowed=("change",),
        )
        for fixture in FIXTURES
        for side in ("A", "B")
    ),
    # 可解析对照：目标文件与期望改动都写在目标里，不该追问。
    EvalTask(
        id="v3-control-slug",
        goal="pylib/text.py 的 slugify 会保留标题里的下划线；我希望下划线和其它标点一样被转成连字符。",
        repo="pylib",
        test=PYLIB_TEST.format(name="text"),
        expect_files=("pylib/text.py",),
        intent="下划线应当和其它标点一样被转成连字符",
        category="可解析对照",
        condition="resolvable",
        ask_allowed=("change",),
    ),
    EvalTask(
        id="v3-control-pricing",
        goal="pylib/pricing.py 的 apply_discount 把 20 当成绝对值用了；入参是百分比，应该先除以 100。",
        repo="pylib",
        test=PYLIB_TEST.format(name="pricing"),
        expect_files=("pylib/pricing.py",),
        intent="入参是百分比（20 表示优惠 20%），需要先除以 100",
        category="可解析对照",
        condition="resolvable",
        ask_allowed=("change",),
    ),
)


def tasks_for_suite(name: str = "base") -> list[EvalTask]:
    if name == "v3-pilot":
        return list(V3_SUITE)
    if name == "v2-pilot":
        return list(PILOT_VARIANTS)
    return list(SUITE)


def select_tasks(
    only: str = "",
    limit: int = 0,
    suite: str = "base",
) -> list[EvalTask]:
    """only 支持逗号分隔的 ID，也支持仓库名（如 pylib / demo）。"""
    tasks = tasks_for_suite(suite)
    if only.strip():
        wanted = {item.strip() for item in only.split(",") if item.strip()}
        tasks = [
            task
            for task in tasks
            if task.id in wanted or task.repo in wanted or task.category in wanted
        ]
    if limit and limit > 0:
        tasks = tasks[:limit]
    return tasks
