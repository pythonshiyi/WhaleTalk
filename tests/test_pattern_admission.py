"""成功模式准入与失败口径一致性（本轮修复的回归锁）。

两个历史坑：
1. 成功模式库被「一次性调用」塞满——实测 50 条里多数是搜索词，导致注入窗口
   （3 条 / 1500 字符）全是噪声，而「已验证工具链」退化成"这些工具能用"。
2. 失败判定口径在两处手抄且**双向漂移**：jobs.py 只认 4 个前缀，shared 有 11 个，
   且 jobs 写的「权限被拒绝」在 shared 里叫「权限拒绝」——同一轮调用在作业记录里
   是 failed、在失败模式库里是成功，失败经验因此根本落不了盘。
"""
import shared


def test_pattern_shape_rejects_all_volatile_args():
    """参数全是易变字段（query/url/code…）→ 无形状可复用。"""
    assert shared.pattern_shape("search_web", {"query": "许飞 画地为牢"}) is None
    assert shared.pattern_shape("fetch_url", {"url": "https://example.com/a"}) is None
    assert shared.pattern_shape("run_python", {"code": "print(1)"}) is None
    assert shared.pattern_shape("run_command", {"command": "dir"}) is None


def test_tool_level_exclusion_is_separate_from_shape():
    """两层准入各管一段：read_file 有结构参数（形状成立），但工具级被排除。

    区分开很重要——只靠形状拦不住 read_file（max_lines/path 里 path 是易变的、
    max_lines 不是），只靠工具级也拦不住 chart_render 的一次性 data。
    """
    assert shared.pattern_shape("read_file", {"path": "a.py", "max_lines": 50}) == "read_file{max_lines,path}"
    assert "read_file" in shared.PATTERN_SKIP_TOOLS


def test_pattern_shape_keeps_structural_args():
    """结构性参数（sheet/type/format…）保留形状，值不参与。"""
    a = shared.pattern_shape("write_excel", {"path": "a.xlsx", "sheet": "S1"})
    b = shared.pattern_shape("write_excel", {"path": "b.xlsx", "sheet": "S2"})
    assert a == b == "write_excel{path,sheet}"
    assert shared.pattern_shape("chart_render", {"type": "bar", "data": [1]}) == "chart_render{data,type}"


def test_pattern_shape_accepts_json_strings():
    assert shared.pattern_shape("chart_render", '{"type":"line","data":[]}') == "chart_render{data,type}"
    assert shared.pattern_shape("chart_render", "not-json") is None


def test_one_off_tools_are_excluded():
    for tool in ("search_web", "fetch_url", "read_file", "run_command", "run_python"):
        assert tool in shared.PATTERN_SKIP_TOOLS


def test_pattern_min_hits_is_two():
    assert shared.PATTERN_MIN_HITS == 2


def test_fail_prefixes_single_source():
    """jobs 的失败口径必须与 shared 完全一致（不得再手抄）。"""
    import jobs
    assert tuple(jobs._fail_prefixes()) == tuple(shared.TOOL_RESULT_FAIL_PREFIXES)


def test_fold_events_marks_permission_denied_as_failed():
    """回归：`权限拒绝：…` 必须判失败（旧 jobs 写的是「权限被拒绝」，永不命中）。"""
    import jobs

    steps = jobs.fold_events([(0, "tool", {"name": "read_project_file",
                                           "result": "权限拒绝：只能读取项目目录内的文件"})])
    assert steps[0]["status"] == "failed"


def test_fold_events_marks_unreached_goal_as_failed():
    """`未能…` 属 shared 的后缀口径，jobs 曾把它算成功。"""
    import jobs

    steps = jobs.fold_events([(0, "tool", {"name": "screen_find_click",
                                           "result": "未能定位目标控件"})])
    assert steps[0]["status"] == "failed"


def test_fold_events_keeps_success_as_done():
    import jobs

    steps = jobs.fold_events([(0, "tool", {"name": "get_date", "result": "2026-11-28"})])
    assert steps[0]["status"] == "done"
