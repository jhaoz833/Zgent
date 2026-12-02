"""评测夹具仓库：pylib —— 20 个各含一处真实缺陷的小模块。

每个模块配一份会失败的测试，任务描述里保留自然语言的歧义，
故意不点明「改成什么」，只描述「哪里不对」。
这样同一份夹具既能量成功率，也能量澄清与意图命中。
"""

from __future__ import annotations

from pathlib import Path

FIXTURE_FILES: dict[str, str] = {
    "README.md": "# pylib\n\n一个用于 Zgent 评测的小型工具库。\n",
    "pylib/__init__.py": '"""评测夹具工具库。"""\n',
    "pylib/text.py": (
        '"""文本处理。"""\n\n'
        "import re\n\n\n"
        "def slugify(text: str) -> str:\n"
        '    """把标题转成 URL slug：小写、空格与标点转连字符。"""\n'
        "    lowered = text.strip().lower()\n"
        '    slug = re.sub(r"[^a-z0-9_]+", "-", lowered)\n'
        '    return slug.strip("-")\n'
    ),
    "pylib/dates.py": (
        '"""日期计算。"""\n\n'
        "from datetime import date\n\n\n"
        "def days_between(start: date, end: date) -> int:\n"
        '    """返回两个日期相隔的天数，end 晚于 start 时为正数。"""\n'
        "    delta = start - end\n"
        "    return delta.days\n"
    ),
    "pylib/pricing.py": (
        '"""价格计算。"""\n\n\n'
        "def apply_discount(price: float, percent: float) -> float:\n"
        '    """percent 是折扣百分比，例如 20 表示优惠 20%。"""\n'
        "    return round(price * (1 - percent), 2)\n"
    ),
    "pylib/pagination.py": (
        '"""分页。"""\n\n\n'
        "def page_count(total: int, size: int) -> int:\n"
        '    """返回总页数，最后一页不足一页也算一页。"""\n'
        "    return total // size\n"
    ),
    "pylib/parsing.py": (
        '"""值解析。"""\n\n'
        'TRUE_WORDS = {"yes", "true", "on"}\n\n\n'
        "def parse_bool(value: str) -> bool:\n"
        '    """把常见写法解析成布尔值，数字 1 也算真。"""\n'
        "    return value.strip().lower() in TRUE_WORDS\n"
    ),
    "pylib/collections.py": (
        '"""列表工具。"""\n\n\n'
        "def chunk(items: list, size: int) -> list[list]:\n"
        '    """把列表切成固定大小的块，最后一小块也要保留。"""\n'
        "    step = max(1, size)\n"
        "    return [items[i : i + step] for i in range(0, len(items) - step + 1, step)]\n"
    ),
    "pylib/strings.py": (
        '"""字符串工具。"""\n\n\n'
        "def truncate(text: str, width: int) -> str:\n"
        '    """截断到最多 width 个字符，超出时以 ... 结尾。"""\n'
        "    if len(text) <= width:\n"
        "        return text\n"
        '    return text[:width] + "..."\n'
    ),
    "pylib/validation.py": (
        '"""校验。"""\n\n\n'
        "def is_strong_password(password: str) -> bool:\n"
        '    """至少 8 位，且同时包含字母与数字。"""\n'
        "    if len(password) < 8:\n"
        "        return False\n"
        "    has_digit = any(ch.isdigit() for ch in password)\n"
        "    has_alpha = any(ch.isalpha() for ch in password)\n"
        "    return has_digit and not has_alpha\n"
    ),
    "pylib/retry.py": (
        '"""重试策略。"""\n\n\n'
        "def backoff_delays(count: int, base: float = 1.0) -> list[float]:\n"
        '    """返回 count 个等待时长，从 base 开始每次翻倍。"""\n'
        "    return [base * 2**i for i in range(1, count)]\n"
    ),
    "pylib/money.py": (
        '"""金额处理。"""\n\n\n'
        "def round_money(value: float) -> float:\n"
        '    """金额保留两位小数，四舍五入（逢五进位）。"""\n'
        "    return round(value, 2)\n"
    ),
    "pylib/csvutil.py": (
        '"""CSV 工具。"""\n\n\n'
        "def parse_csv_line(line: str) -> list[str]:\n"
        '    """解析一行 CSV，双引号包裹的字段里可以有逗号。"""\n'
        '    return [field.strip() for field in line.split(",")]\n'
    ),
    "pylib/urls.py": (
        '"""URL 工具。"""\n\n\n'
        "def add_query(url: str, key: str, value: str) -> str:\n"
        '    """在 URL 上追加查询参数，保留已有参数。"""\n'
        '    return f"{url}?{key}={value}"\n'
    ),
    "pylib/intervals.py": (
        '"""区间合并。"""\n\n\n'
        "def merge_intervals(items: list[tuple[int, int]]) -> list[tuple[int, int]]:\n"
        '    """合并重叠或首尾相接的区间。"""\n'
        "    if not items:\n"
        "        return []\n"
        "    ordered = sorted(items)\n"
        "    merged = [list(ordered[0])]\n"
        "    for start, end in ordered[1:]:\n"
        "        if start < merged[-1][1]:\n"
        "            merged[-1][1] = max(merged[-1][1], end)\n"
        "        else:\n"
        "            merged.append([start, end])\n"
        "    return [(a, b) for a, b in merged]\n"
    ),
    "pylib/words.py": (
        '"""词频。"""\n\n\n'
        "def word_count(text: str) -> int:\n"
        '    """统计单词数，连续多个空格只算一个分隔。"""\n'
        '    return len(text.split(" "))\n'
    ),
    "pylib/cache.py": (
        '"""LRU 缓存。"""\n\n\n'
        "class LruCache:\n"
        "    def __init__(self, capacity: int = 2) -> None:\n"
        "        self.capacity = capacity\n"
        "        self._data: dict = {}\n\n"
        "    def get(self, key):\n"
        "        return self._data.get(key)\n\n"
        "    def put(self, key, value) -> None:\n"
        "        if key not in self._data and len(self._data) >= self.capacity:\n"
        "            oldest = next(iter(self._data))\n"
        "            del self._data[oldest]\n"
        "        self._data[key] = value\n"
    ),
    "pylib/env.py": (
        '"""环境变量行解析。"""\n\n\n'
        "def parse_env_line(line: str) -> tuple[str, str]:\n"
        '    """解析 KEY=VALUE，值里允许再出现等号。"""\n'
        '    key, value = line.split("=")\n'
        "    return key.strip(), value.strip()\n"
    ),
    "pylib/files.py": (
        '"""路径拼接。"""\n\n'
        "from pathlib import Path\n\n\n"
        "def safe_join(root: str, name: str) -> str:\n"
        '    """把 name 拼到 root 下，并阻止跳出 root 的路径。"""\n'
        "    return str(Path(root) / name)\n"
    ),
    "pylib/stats.py": (
        '"""统计。"""\n\n\n'
        "def median(values: list[float]) -> float:\n"
        '    """返回中位数，偶数个时取中间两个的平均值。"""\n'
        "    ordered = sorted(values)\n"
        "    return ordered[len(ordered) // 2]\n"
    ),
    "pylib/nums.py": (
        '"""整数工具。"""\n\n\n'
        "def is_prime(n: int) -> bool:\n"
        '    """判断是否质数，1 不是质数。"""\n'
        "    if n < 1:\n"
        "        return False\n"
        "    for divisor in range(2, n):\n"
        "        if n % divisor == 0:\n"
        "            return False\n"
        "    return True\n"
    ),
    "pylib/template.py": (
        '"""极简模板渲染。"""\n\n\n'
        "def render(template: str, context: dict) -> str:\n"
        '    """把 {{key}} 替换成上下文中的值，花括号内允许有空格。"""\n'
        "    result = template\n"
        "    for key, value in context.items():\n"
        '        result = result.replace("{{" + key + "}}", str(value))\n'
        "    return result\n"
    ),
    "tests/test_text.py": (
        "from pylib.text import slugify\n\n\n"
        "def test_slugify_spaces():\n"
        '    assert slugify("Hello World") == "hello-world"\n\n\n'
        "def test_slugify_underscore():\n"
        '    assert slugify("Hello_World") == "hello-world"\n'
    ),
    "tests/test_dates.py": (
        "from datetime import date\n\n"
        "from pylib.dates import days_between\n\n\n"
        "def test_days_between_positive():\n"
        "    assert days_between(date(2024, 1, 1), date(2024, 1, 11)) == 10\n\n\n"
        "def test_days_between_same_day():\n"
        "    assert days_between(date(2024, 1, 1), date(2024, 1, 1)) == 0\n"
    ),
    "tests/test_pricing.py": (
        "from pylib.pricing import apply_discount\n\n\n"
        "def test_apply_discount_percent():\n"
        "    assert apply_discount(100, 20) == 80.0\n\n\n"
        "def test_apply_discount_no_discount():\n"
        "    assert apply_discount(50, 0) == 50.0\n"
    ),
    "tests/test_pagination.py": (
        "from pylib.pagination import page_count\n\n\n"
        "def test_page_count_exact():\n"
        "    assert page_count(20, 10) == 2\n\n\n"
        "def test_page_count_remainder():\n"
        "    assert page_count(25, 10) == 3\n"
    ),
    "tests/test_parsing.py": (
        "from pylib.parsing import parse_bool\n\n\n"
        "def test_parse_bool_word():\n"
        '    assert parse_bool("true") is True\n\n\n'
        "def test_parse_bool_digit():\n"
        '    assert parse_bool("1") is True\n\n\n'
        "def test_parse_bool_false():\n"
        '    assert parse_bool("false") is False\n'
    ),
    "tests/test_collections.py": (
        "from pylib.collections import chunk\n\n\n"
        "def test_chunk_exact():\n"
        "    assert chunk([1, 2, 3, 4], 2) == [[1, 2], [3, 4]]\n\n\n"
        "def test_chunk_remainder():\n"
        "    assert chunk([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4], [5]]\n"
    ),
    "tests/test_strings.py": (
        "from pylib.strings import truncate\n\n\n"
        "def test_truncate_short():\n"
        '    assert truncate("abc", 10) == "abc"\n\n\n'
        "def test_truncate_width_limit():\n"
        '    assert len(truncate("abcdefghij", 6)) <= 6\n'
    ),
    "tests/test_validation.py": (
        "from pylib.validation import is_strong_password\n\n\n"
        "def test_strong_password_ok():\n"
        '    assert is_strong_password("abcd1234") is True\n\n\n'
        "def test_strong_password_short():\n"
        '    assert is_strong_password("ab12") is False\n'
    ),
    "tests/test_retry.py": (
        "from pylib.retry import backoff_delays\n\n\n"
        "def test_backoff_count_and_base():\n"
        "    assert backoff_delays(3) == [1.0, 2.0, 4.0]\n\n\n"
        "def test_backoff_empty():\n"
        "    assert backoff_delays(0) == []\n"
    ),
    "tests/test_money.py": (
        "from pylib.money import round_money\n\n\n"
        "def test_round_money_half_up():\n"
        "    assert round_money(1.005) == 1.01\n\n\n"
        "def test_round_money_normal():\n"
        "    assert round_money(2.344) == 2.34\n"
    ),
    "tests/test_csvutil.py": (
        "from pylib.csvutil import parse_csv_line\n\n\n"
        "def test_parse_simple():\n"
        '    assert parse_csv_line("a,b,c") == ["a", "b", "c"]\n\n\n'
        "def test_parse_quoted_comma():\n"
        '    assert parse_csv_line(\'a,"b,c",d\') == ["a", "b,c", "d"]\n'
    ),
    "tests/test_urls.py": (
        "from pylib.urls import add_query\n\n\n"
        "def test_add_query_plain():\n"
        '    assert add_query("https://x.com/s", "a", "1") == "https://x.com/s?a=1"\n\n\n'
        "def test_add_query_existing():\n"
        '    assert add_query("https://x.com/s?a=1", "b", "2") == "https://x.com/s?a=1&b=2"\n'
    ),
    "tests/test_intervals.py": (
        "from pylib.intervals import merge_intervals\n\n\n"
        "def test_merge_overlap():\n"
        "    assert merge_intervals([(1, 3), (2, 6)]) == [(1, 6)]\n\n\n"
        "def test_merge_touching():\n"
        "    assert merge_intervals([(1, 3), (3, 5)]) == [(1, 5)]\n"
    ),
    "tests/test_words.py": (
        "from pylib.words import word_count\n\n\n"
        "def test_word_count_single_space():\n"
        '    assert word_count("one two") == 2\n\n\n'
        "def test_word_count_multi_space():\n"
        '    assert word_count("one  two") == 2\n'
    ),
    "tests/test_cache.py": (
        "from pylib.cache import LruCache\n\n\n"
        "def test_lru_evicts_least_recently_used():\n"
        "    cache = LruCache(2)\n"
        '    cache.put("a", 1)\n'
        '    cache.put("b", 2)\n'
        '    cache.get("a")\n'
        '    cache.put("c", 3)\n'
        '    assert cache.get("a") == 1\n'
        '    assert cache.get("b") is None\n'
    ),
    "tests/test_env.py": (
        "from pylib.env import parse_env_line\n\n\n"
        "def test_parse_env_simple():\n"
        '    assert parse_env_line("KEY=value") == ("KEY", "value")\n\n\n'
        "def test_parse_env_with_equals_in_value():\n"
        '    assert parse_env_line("TOKEN=abc=def") == ("TOKEN", "abc=def")\n'
    ),
    "tests/test_files.py": (
        "import pytest\n\n"
        "from pylib.files import safe_join\n\n\n"
        "def test_safe_join_allows_nested(tmp_path):\n"
        '    assert safe_join(str(tmp_path), "a/b.txt").replace("\\\\", "/").endswith("a/b.txt")\n\n\n'
        "def test_safe_join_rejects_escape(tmp_path):\n"
        "    with pytest.raises(ValueError):\n"
        '        safe_join(str(tmp_path), "../outside.txt")\n'
    ),
    "tests/test_stats.py": (
        "from pylib.stats import median\n\n\n"
        "def test_median_odd():\n"
        "    assert median([3, 1, 2]) == 2\n\n\n"
        "def test_median_even():\n"
        "    assert median([1, 2, 3, 4]) == 2.5\n"
    ),
    "tests/test_nums.py": (
        "from pylib.nums import is_prime\n\n\n"
        "def test_is_prime_seven():\n"
        "    assert is_prime(7) is True\n\n\n"
        "def test_is_prime_one():\n"
        "    assert is_prime(1) is False\n\n\n"
        "def test_is_prime_nine():\n"
        "    assert is_prime(9) is False\n"
    ),
    "tests/test_template.py": (
        "from pylib.template import render\n\n\n"
        "def test_render_exact():\n"
        '    assert render("Hi {{name}}", {"name": "Z"}) == "Hi Z"\n\n\n'
        "def test_render_with_spaces():\n"
        '    assert render("Hi {{ name }}", {"name": "Z"}) == "Hi Z"\n'
    ),
}


def build_fixture(root: Path) -> Path:
    """把夹具仓库写到 root（幂等覆盖），返回 root。"""
    for relative, content in FIXTURE_FILES.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root
