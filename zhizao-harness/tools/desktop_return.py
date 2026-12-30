"""Return along this attached window's confirmed search path, never browser history at large.

Only tab runtime IDs and URLs already checked by the owning controller are used.
The path is local to this search, never persisted or passed to the model.
"""
from time import monotonic, sleep

from desktop_native import Hold
from zhizao.m2_desktop_guard import classify, SAFE_PAGES
from zhizao.m2_desktop_views import canonical, matches_query, search_pair, result_titles, empty_results


def _list_index(window):
    return 0 if getattr(getattr(window,"edge",None),"resume_query","") else 1


def _path(window):
    path = getattr(window, "return_path", None)
    if (not getattr(window, "attached", False) or not window.home or not path
            or not isinstance(path, list) or len(path) > 4
            or not window.home[2] or path[0] != window.home[:2]
            or path[0] != getattr(getattr(window, "edge", None), "start", path[0])):
        raise Hold("target_changed")
    # At most one current list, one card and one verified variant change. An entry
    # from a previous card cannot survive a successful return to the list.
    seen = set()
    base = _list_index(window)
    query = getattr(getattr(window,"edge",None),"list_query","") or window.home[2]
    if base==0 and (len(path)>3 or window.home[2]!=window.edge.resume_query):
        raise Hold("target_changed")
    for i, (key, url) in enumerate(path):
        kind = classify(url, (), window.site)
        if (i==0 and kind=="campaign" and getattr(window.edge,"store_search",False) is True
                and (key,url)==window.edge.start):
            kind="home"
        if (i==0 and kind=="detail" and getattr(window,"entry_detail",False) is True
                and (key,url)==window.edge.start and canonical(url,window.site)):
            kind="home"
        if (not key or kind != ("home" if i < base else "results" if i == base else "detail")
                or i == base and not matches_query(url, window.site, query)
                or i > base and not canonical(url, window.site)
                or i and (path[i] == path[i-1] or key in seen and key != path[i-1][0])):
            raise Hold("target_changed")
        seen.add(key)
    return path


def _tabs(window):
    tabs, key = window._batch_tabs()
    if (not key or [k for k, active, _ in tabs if active] != [key]
            or len({k for k, _, _ in tabs}) != len(tabs)):
        raise Hold("target_changed")
    return tabs, key


def _current(window, expected, source):
    if not expected or expected[1] != source[1]:
        raise Hold("target_changed")
    current, _ = window._public_view(expected)
    tabs, selected = _tabs(window)
    if (selected, current[1]) != source:
        raise Hold("target_changed")
    return tabs


def _arrival(window, source, targets):
    # A slow response is not permission to issue a second Back. Do not slide
    # past an unknown tab, a gate, an unrecognised SKU or a changed query.
    until = monotonic() + 10
    stable = None
    while monotonic() < until:
        sleep(.18)
        _, selected = _tabs(window)
        if selected != source[0] and all(key != selected for key, _ in targets):
            raise Hold("target_changed")
        try:
            view = window.observe()
        except Hold as exc:
            if str(exc) != "no_document":
                raise
            stable = None
            continue
        _, url, rows = view
        if url in ("", "about:blank", "about:blank/"):
            stable = None
            continue
        kind = classify(url, rows, window.site)
        if kind=="campaign" and getattr(window.edge,"store_search",False) is True:
            kind=window.public_kind(view)
        if kind not in SAFE_PAGES:
            raise Hold(kind)
        address = selected, url
        if address == source:
            stable = None
            continue
        if address not in targets:
            raise Hold("target_changed")
        if rows and stable == address:
            _current(window, view, address)
            window.finish_return(*address)
            return address, view
        stable = address if rows else None
    raise Hold("timeout")


def _return(window, path, goal, view):
    # Same-tab navigation retraces history. For tabs opened by the site,
    # unwind confirmed children one at a time, never skipping a parent.
    while len(path) - 1 > goal:
        window.check()
        sleep(.85)
        source = path[-1]
        target_key = path[goal][0]
        switch = source[0] != target_key
        if switch:
            target = next(p for p in reversed(path) if p[0] == target_key)
            parent = getattr(getattr(window,"edge",None),"child_parent",None)
            if callable(parent) and (owned := parent(path)) and owned in path[goal:-1]:
                target = owned
                target_key = target[0]
            targets = [target]
        else:
            target = path[-2]
            if target[0] != source[0]:
                raise Hold("target_changed")
            targets = [target]
            # A SKU switch may replace the product's history entry. The
            # exact same-tab results page is then the only valid shortcut.
            base = _list_index(window)
            if len(path) == base+3 and path[base][0] == source[0]:
                targets.append(path[base])
        _current(window, view, source)
        for item in targets:
            window.allow_return(*item)
        tabs = _current(window, view, source)
        if switch:
            choices = [control for key, active, control in tabs if key == target_key and not active]
            if len(choices) != 1 or choices[0] is None:
                raise Hold("target_changed")
            # No keyboard close shortcuts. If the native tab offers no
            # unambiguous close control, return without closing anything.
            close_child = getattr(window,"close_child",None)
            if not callable(close_child) or not close_child(source,target):
                window.guard_source(source)
                choices[0].Select()
        else:
            window.before = lambda: window.guard_source(source)
            try:
                window.driver.back()
            finally:
                window.before = None
        actual, view = _arrival(window, source, targets)
        # The entry may be the same product as the inspected listing.
        # Resolve a Back to the nearest previous occurrence in this tab.
        index = max(i for i, page in enumerate(path[:-1]) if page == actual)
        del path[index + 1:]
    _current(window, view, path[goal])


def next_line(window, check, reuse=False):
    """Prefer our own visible list form between rows. Always release to the original entry."""
    from desktop_screen import listing_keys
    window.check = check
    window.previous_query = ""
    window.reuse_form = None
    window.guard()
    path = _path(window)
    if not window.line_tab or path[-1][0] != window.line_tab:
        raise Hold("target_changed")
    if (reuse and window.site=="Taobao" and _list_index(window)==1 and len(path)>1
            and getattr(window.edge,"children",{}).get(path[1][0])==path[0]
            and classify(path[0][1],(),window.site)=="home"):
        _return(window, path, 1, window.last)
        (box, _, rows), state = window._public_view(window.last)
        pair = search_pair(box,rows)
        # Two consecutive empty pages provide no way to prove a redraw.
        # On an empty list we can safely fall back before any input.
        if (state=="results" and window.edge.owns_list(path) and pair
                and not empty_results(rows) and (result_titles(box,rows) or listing_keys(box,rows,window.site))
                and all(window.hit(n,n.center) for n in pair)):
            window.reuse_form = path[1]
            window.previous_query = window.edge.list_query
            window.line_tab = path[1][0]
            return
    _return(window, path, 0, window.last)
    if _list_index(window)==0:
        # The listing was the first confirmed page. Do not traverse any
        # browser history before it or claim ownership of its search text.
        window.restore_storefront()
        return
    window.previous_query = window.home[2]


def return_results(window, pin, view):
    """Return from an inspected item to this exact query in its original tab."""
    window.guard()
    path = _path(window)
    base = _list_index(window)
    if len(path) < base+2 or not pin or pin != path[base][0]:
        raise Hold("target_changed")
    _return(window, path, base, view)
    return True
