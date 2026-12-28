"""Local-only page state and bounded recovery for read-only desktop procurement.

No DOM, user credential or screenshot leaves this module. An observation never
requests new navigation. The owning controller binds the HWND, purchase scope,
query, product and variant and must recheck them before every action.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit


SAFE_PAGES = frozenset(("home", "results", "detail"))
HANDOFF = frozenset(("signin", "verification", "obscured", "page_error", "browser_prompt",
                     "focus_changed", "target_changed", "user_input"))
PLATFORM_STOPS = frozenset(("account_abnormal", "restricted"))
HARD_STOPS = frozenset((*PLATFORM_STOPS, "unknown_origin", "cancelled",
                        "scope_changed", "window_gone", "timeout"))
MESSAGES = {
    "signin": "请在原窗口完成登录。返回原任务页面后会自动继续，无需重新搜索。",
    "verification": "请在原窗口完成平台验证，恢复原任务页面后会自动继续。",
    "obscured": "暂时无法确认点击位置。若有遮挡请移开，系统会在原页面重新检查，无需手动搜索。",
    "browser_prompt": "浏览器有弹窗（例如“还原页面”）。请在原窗口处理提示，保持该窗口在前台，系统会自动复查。",
    "page_error": "页面提示异常，已暂停操作。原页面恢复后再继续。",
    "account_abnormal": "账号异常，已停止该会话的所有自动操作。请本人在平台核实，系统不会重试。",
    "restricted": "平台限制了访问，已停止该会话的所有自动操作，不会重复搜索或换窗口重试。",
    "unknown_origin": "离开了指定平台的只读范围，已停止操作。",
    "unknown_page": "页面尚未确认，等待原任务页面恢复。",
    "loading": "正在等待页面加载，未重复提交。",
    "focus_changed": "窗口已失去焦点，请回到原窗口并确认继续。",
    "user_input": "输入状态发生变化，已暂停。请确认回到原任务后继续。",
    "target_changed": "页面目标已变化，请回到原任务页面并确认继续。",
    "window_gone": "原窗口已关闭，已停止操作。",
    "scope_changed": "项目、版本或采购项已变化，已停止旧任务。",
    "cancelled": "本次选型已取消。",
    "timeout": "等待原页面恢复超时，已停止自动操作。",
}
_MANUAL = frozenset(("focus_changed", "target_changed", "user_input"))
_AUTH = {
    "JD": {"passport.jd.com", "passport.m.jd.com", "plogin.m.jd.com", "plogin.jd.com"},
    "Taobao": {"login.taobao.com", "login.m.taobao.com", "login.tmall.com", "login.m.tmall.com"},
}
_VERIFY = {
    "JD": {"safe.jd.com", "aq.jd.com", "verify.jd.com", "cfe.m.jd.com", "sec.jd.com"},
    "Taobao": {"sec.taobao.com", "sec.tmall.com", "captcha.taobao.com", "captcha.tmall.com"},
}
_PUBLIC = {
    "JD": {"www.jd.com", "search.jd.com", "item.jd.com"},
    "Taobao": {"www.taobao.com", "s.taobao.com", "item.taobao.com", "detail.tmall.com"},
}
_ACCOUNT = re.compile(
    r"(?:账[号户]|帐[号户])(?:当前|状态|登录|访问|安全|使用|操作|存在|出现|检测到|有|已|被|可能|暂时|发生|遭到|暂|：|:){0,5}"
    r"(?:异常|风险|隐患|受限|限制|冻结|锁定|封禁|被盗|违规|禁止登录|无法登录|暂停(?:使用|登录))|"
    r"(?:限制|禁止|暂停)(?:该|此|您的?)?(?:账[号户]|帐[号户])(?:登录|访问|使用)|"
    r"(?:异常|风险)(?:账号|账户)|account(?:suspended|restricted|locked|abnormal|atrisk)", re.I)
_RESTRICTED = re.compile(
    r"(?:访问|操作|请求|登录|查询|搜索)(?:次数|频率)?(?:过于|太过|太|较|过)?(?:频繁|过快|过高|超限)|"
    r"(?:访问|请求|操作|流量|环境)(?:已|存在|有|受到|被|暂时|安全){0,3}"
    r"(?:受限|限制|风险|拒绝)|禁止访问|您暂无权限|限制访问|访问被拒绝|toomanyrequests|accessdenied", re.I)
_CHALLENGE = re.compile(
    r"安全验证|按住滑块|拖动.{0,7}滑块|滑动验证|验证失败|请完成验证|请依次点击|验证后继续|"
    r"请通过验证|请进行验证|人机验证|点击.{0,6}验证|verifyyouarehuman|areyouarobot", re.I)
_PAGE_ERROR = re.compile(
    r"当前(?:页面|界面)异常|页面访问异常|页面出现异常|访问出错|网络开小差|网络异常[，,]?请稍后|页面不存在")
_SIGNIN = re.compile(
    r"^(?:请(?:先)?|使用)?(?:手机)?(?:扫码|短信验证码|扫码安全|密码|验证码|扫描二维码|二维码|短信)登录$|"
    r"手机扫码安全登录.{0,120}(?:密码登录|短信登录)|(?:密码登录|短信登录).{0,120}手机扫码安全登录|"
    r"请先登录(?:后|[，,。!！]|$)|登录后(?:方可|即可|才能|才可|可)?(?:继续|搜索|查看更多|查看商品|查看详情)|"
    r"^(?:京东(?:商城)?[-_·—]?(?:用户|会员|账号|欢迎)?登录|欢迎登录(?:京东(?:商城)?|淘宝(?:网)?)?)$")
_FORBIDDEN_QUERY = re.compile(
    r"^(?:action|do|method|checkout|trade|addcart|addtocart|buy|buynow|pay|order|submit|redirect|redirecturl|returnurl|targeturl)$",
    re.I)


def cooldown_seconds(rows):
    """Extract only an explicit duration from a public platform warning."""
    labels=[getattr(n,"name","")[:250] for n in rows if getattr(n,"role",0) not in (50003,50004)
            and not getattr(n,"product","") and isinstance(getattr(n,"name",""),str)]
    text=" ".join(labels)
    seconds=3600
    for hit in _RESTRICTED.finditer(text):
        notice=text[max(0,hit.start()-18):hit.end()+88]
        for n,unit in re.findall(r"(?:请等待|等待|请于|请在|间隔|请过|限流|暂停|限制)?\s*(\d{1,6})\s*(小时|分钟|天|秒)"
                                 r"\s*(?:以后|后|再试|重试|再访问|恢复)",notice):
            seconds=max(seconds,int(n)*{"小时":3600,"分钟":60,"天":86400,"秒":1}[unit])
    return seconds


def _notice(rows):
    # Use only rendered labels, never edit values, product links or metadata.
    # Treat split lines in a dialog ("账号" + "异常") as a single warning too.
    labels = []
    for row in rows:
        if getattr(row, "product", "") or getattr(row, "role", 0) in (50003, 50004):
            continue
        name = getattr(row, "name", "")
        if isinstance(name, str) and name:
            labels.append(re.sub(r"[\s\u200b-\u200d\ufeff]+", "", name[:512]))
    joined = "".join(labels)
    if _ACCOUNT.search(joined):
        return "account_abnormal"
    if _RESTRICTED.search(joined):
        return "restricted"
    if _CHALLENGE.search(joined):
        return "verification"
    if _PAGE_ERROR.search(joined):
        return "page_error"
    if any(_SIGNIN.search(label) for label in labels):
        return "signin"
    return None


def classify(url, rows, platform="JD"):
    """Return only a fixed reason. A normal shop header is not a login request."""
    if platform not in _PUBLIC or not isinstance(url, str) or len(url) > 8192:
        return "unknown_origin"
    if re.search(r"[\x00-\x20\\\x7f]", url):
        return "unknown_origin"
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        if (parsed.scheme != "https" or parsed.netloc.lower() != host
                or host not in (_PUBLIC[platform] | _AUTH[platform] | _VERIFY[platform])):
            return "unknown_origin"
    except (TypeError, ValueError):
        return "unknown_origin"
    notice = _notice(rows)
    if notice in PLATFORM_STOPS:
        return notice
    if host in _VERIFY[platform] or re.search(r"/(?:captcha|punish|verify)(?:[./]|$)", parsed.path, re.I):
        return "verification"
    if notice:
        return notice
    if host in _AUTH[platform]:
        return "signin"
    try:
        query = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=128)
    except ValueError:
        return "unknown_page"
    if (any(_FORBIDDEN_QUERY.fullmatch(key.replace("_", "").replace("-", "")) for key in query)
            or re.search(r"checkout|buynow|addtocart|payment|order", parsed.fragment, re.I)):
        return "unknown_page"
    if (host in ("www.jd.com", "www.taobao.com") and parsed.path in ("", "/", "/index.htm","/index.html")
            or host=="www.taobao.com" and parsed.path=="/index.php"):
        return "home"
    # An opt-in storefront recovery may leave a public campaign. This is
    # deliberately NOT a SAFE_PAGE and cannot be searched or captured.
    if (host=="www.taobao.com" and platform=="Taobao" and
            re.fullmatch(r"/(?:wow|markets?|activity|campaign|promotion)/(?:[A-Za-z0-9_-]+/){0,8}[A-Za-z0-9_-]*(?:\.html?)?",parsed.path)
            and not re.search(r"mytaobao|passport|order|login|user|cart|auth|member|account|address|pay|trade|buy|"
                              r"callback|redirect|verification|captcha|security|error|seller|punish|verify",parsed.path,re.I)
            and not parsed.fragment and not any(re.search("url|redirect|login|token|trade|account|auth|verify",k,re.I) for k in query)):
        return "campaign"
    if host in ("search.jd.com", "s.taobao.com") and parsed.path.lower() in ("/search", "/search/"):
        return "results"
    if host == "item.jd.com" and re.fullmatch(r"/(?:\d{1,20}|product/[A-Za-z0-9_-]{22})\.html", parsed.path):
        return "detail"
    if (host in ("item.taobao.com", "detail.tmall.com") and re.fullmatch(r"/item\.html?/?", parsed.path, re.I)
            and len(query.get("id", ())) == 1 and re.fullmatch(r"[0-9]{1,20}", query["id"][0])):
        return "detail"
    return "unknown_page"


class Recovery:
    """Pure, bounded transition function. Only the controller may dispatch input.

    On every observation the controller also provides a fresh target check.
    An explicit user confirmation never overrides a hard stop or wrong target.
    A new instance is owned by each new step, not by each poll.
    """

    def __init__(self, expected, max_polls=180, stable=2):
        self.expected = frozenset((expected,)) if isinstance(expected, str) else frozenset(expected)
        if not self.expected or not self.expected <= SAFE_PAGES:
            raise ValueError("expected a public purchase page")
        if type(max_polls) is not int or type(stable) is not int or not 1 <= stable <= max_polls <= 10000:
            raise ValueError("invalid recovery bound")
        self.max_polls = max_polls
        self.stable = stable
        self.reason = None
        self.events = []
        self._polls = self._count = 0
        self._previous = None
        self._manual = self._stopped = False

    def _set(self, code):
        if self.reason != code:
            self.events.append(code or "resumed")
        self.reason = code

    def observe(self, code, *, same_target=True, ready=True, manual=False):
        if self._stopped:
            return "stop"
        if code in HARD_STOPS:
            self._set(code)
            self._stopped = True
            return "stop"
        self._polls += 1
        if self._polls > self.max_polls:
            self._set("timeout")
            self._stopped = True
            return "stop"
        if code in HANDOFF or code in SAFE_PAGES and (not same_target or code not in self.expected):
            self._count = 0
            reason = code if code in HANDOFF else "target_changed"
            if reason in _MANUAL:
                self._manual = True
            self._set(reason)
            return "handoff"
        if code not in self.expected or not ready:
            self._count = 0
            self._set("loading" if code == "loading" or code in self.expected else "unknown_page")
            return "wait"
        if self._manual:
            if manual is not True:
                self._set("target_changed")
                return "handoff"
            self._manual = False
        self._count = self._count + 1 if self._previous == code else 1
        self._previous = code
        if self.reason and self._count < self.stable:
            return "wait"
        self._set(None)
        return "continue"
