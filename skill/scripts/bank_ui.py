"""生成题库页面：只读浏览，或带导出按钮的编辑页。

用法：
  python bank_ui.py --bank runs/<ts>/bank                      # 只读浏览
  python bank_ui.py --bank runs/<ts>/bank --mode edit           # 编辑页，导出 .bankpatch

只读页把所有内容与图片内联，断网可看、可转发。编辑页同样自包含，但带
session_id 与指纹：老师改完导出补丁，页面自锁，agent 收下后重新生成一页。

页面不直接写盘。所有写入都要经过 `apply_bank_patch.py`。
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

import bank_patch as bp  # noqa: E402
from common import PROJECT_ROOT, escape_html, now_iso, read_json  # noqa: E402
from rich_text import rich  # noqa: E402

MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".webp": "image/webp", ".bmp": "image/bmp"}
MAX_INLINE = 20 * 1024 * 1024
KIND_CN = {"choice": "选择", "fill": "填空", "solve": "解答", "draw": "作图"}


# ---------------------------------------------------------------- 数据
def load_topics() -> dict[str, dict]:
    """考点枚举表：编号 → {名称, 上级}。找不到就返回空表，页面只显示编号。"""
    for base in (PROJECT_ROOT, Path.cwd()):
        p = base / "考点枚举表.csv"
        if not p.is_file():
            continue
        import csv
        out: dict[str, dict] = {}
        with open(p, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                key = (row.get("编号") or "").strip()
                if key:
                    out[key] = {"name": (row.get("名称") or "").strip(),
                                "parent": (row.get("上级考点") or "").strip()}
        return out
    return {}


def parse_filter(text: str) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for part in (text or "").split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise SystemExit(f"[失败] 筛选条件要写成 key=value：{part!r}")
        key, value = part.split("=", 1)
        key = key.strip()
        if key not in ("topic", "year", "question", "kind"):
            raise SystemExit(f"[失败] 不认识的筛选键 {key!r}，可用 topic/year/question/kind")
        out.setdefault(key, set()).update(v.strip() for v in value.split("|") if v.strip())
    return out


def load_snapshot(bank: Path, filt: dict[str, set[str]]) -> dict:
    years = bp.years_of(bank)
    if not years:
        raise SystemExit(f"[失败] 题库里没有 paper.xml：{bank}")
    out: list[dict] = []
    total_fig_bytes = 0
    for year in years:
        if filt.get("year") and year not in filt["year"]:
            continue
        ydir = bank / year
        figs_path = ydir / "figures.json"
        manifest: dict[str, dict] = {}
        if figs_path.is_file():
            for f in json.loads(figs_path.read_text(encoding="utf-8")).get("figures") or []:
                manifest[f.get("file") or ""] = f

        from lxml import etree
        root = etree.fromstring((ydir / "paper.xml").read_bytes(),
                                etree.XMLParser(remove_blank_text=False))
        for q in root.findall("items/question"):
            no = q.get("no") or ""
            if filt.get("question") and no not in filt["question"]:
                continue
            blanks = []
            for b in q.findall("blank"):
                aimg = b.findtext("answerImage") or ""
                ans_fig = None
                if aimg:
                    p = ydir / aimg
                    if p.is_file():
                        raw = p.read_bytes()
                        total_fig_bytes += len(raw)
                        entry = manifest.get(aimg) or {}
                        ans_fig = {
                            "file": aimg,
                            "caption": entry.get("caption") or "",
                            "sha256": entry.get("sha256") or "",
                            "data": "data:%s;base64,%s" % (
                                MIME.get(p.suffix.lower(), "application/octet-stream"),
                                base64.b64encode(raw).decode("ascii")),
                        }
                blanks.append({
                    "id": b.get("id") or "", "sub": b.get("sub") or "",
                    "points": b.get("points") or "", "topic": b.get("topic") or "",
                    "kind": b.get("kind") or "",
                    "answer": b.findtext("answer") or "",
                    "rule": b.findtext("rule") or "",
                    "prompt": b.get("prompt") or "",
                    "answerImage": aimg,
                    "answerFigure": ans_fig,
                })
            if filt.get("kind") and not any(b["kind"] in filt["kind"] for b in blanks):
                continue
            if filt.get("topic") and not any(b["topic"] in filt["topic"] for b in blanks):
                continue

            figures = []
            fig_cache: dict[str, dict] = {}

            def fig_of(rel: str) -> dict:
                nonlocal total_fig_bytes
                if rel in fig_cache:
                    return fig_cache[rel]
                path = ydir / rel
                if not path.is_file():
                    item = {"file": rel, "caption": "", "sha256": "", "missing": True,
                            "data": ""}
                else:
                    raw = path.read_bytes()
                    total_fig_bytes += len(raw)
                    item = {
                        "file": rel,
                        "caption": (manifest.get(rel) or {}).get("caption") or "",
                        "sha256": (manifest.get(rel) or {}).get("sha256") or "",
                        "missing": False,
                        "data": "data:%s;base64,%s" % (
                            MIME.get(path.suffix.lower(), "application/octet-stream"),
                            base64.b64encode(raw).decode("ascii")),
                    }
                fig_cache[rel] = item
                return item

            def refs(text: str) -> list[str]:
                return [x.strip() for x in (text or "").split(";") if x.strip()]

            for rel in refs(q.get("figure") or ""):
                figures.append(fig_of(rel))

            subs = []
            for s in q.findall("sub"):
                subs.append({
                    "no": s.get("no") or "",
                    "text": s.text or "",
                    "figures": [fig_of(r) for r in refs(s.get("figure") or "")],
                })

            out.append({
                "year": year, "no": no, "type": q.get("type") or "",
                "points": q.get("points") or "", "page": q.get("page") or "",
                "stem": q.findtext("stem") or "",
                "options": [{"key": o.get("key") or "", "text": o.text or "",
                             "sub": o.get("sub") or ""}
                            for o in q.findall("option")],
                "subs": subs,
                "blanks": blanks, "figures": figures,
            })

    return {
        "bank": str(bank),
        "generated": now_iso(),
        "fingerprint": bp.bank_fingerprint(bank),
        "years": years,
        "questions": out,
        "figure_bytes": total_fig_bytes,
    }


# ---------------------------------------------------------------- 渲染
CSS = """
:root{--ink:#1b2430;--muted:#66707d;--line:#e3e7ec;--bg:#f7f8fa;--card:#fff;--accent:#3c6e9a;--warn:#a8621b}
*{box-sizing:border-box}
body{margin:0;font:15px/1.65 "Microsoft YaHei","PingFang SC",system-ui,sans-serif;color:var(--ink);background:var(--bg)}
header{position:fixed;top:0;left:0;right:0;z-index:100;background:#fff;
  border-bottom:1px solid var(--line);padding:14px 24px;
  box-shadow:0 2px 6px rgba(20,30,45,.05)}
h1{margin:0 0 6px;font-size:18px;font-weight:600}
.meta{display:flex;flex-wrap:wrap;gap:8px;font-size:12px;color:var(--muted)}
.chip{background:#eef2f6;border-radius:10px;padding:1px 8px;white-space:nowrap}
.app{display:flex;margin-top:var(--hh,72px);
  height:calc(100vh - var(--hh,72px));align-items:stretch}
.activity{width:46px;flex:0 0 46px;background:#eef1f5;border-right:1px solid var(--line);
  display:flex;flex-direction:column;align-items:center;padding:8px 0;gap:4px}
.act{width:34px;height:34px;border:0;border-radius:7px;background:transparent;
  color:#5b6673;cursor:pointer;display:flex;align-items:center;justify-content:center}
.act:hover{background:#e2e7ee}
.act.on{background:#fff;color:var(--accent);box-shadow:0 1px 3px rgba(0,0,0,.08)}
.act{position:relative}
.badge{position:absolute;right:1px;bottom:1px;min-width:15px;height:15px;border-radius:8px;
  background:#d9534f;color:#fff;font-size:10px;line-height:15px;text-align:center;padding:0 4px}
.badge[hidden]{display:none}
.side{width:300px;flex:0 0 300px;overflow:auto;padding:12px 14px 40px;
  border-right:1px solid var(--line);background:#fff}
.side[hidden]{display:none}
main{flex:1;min-width:0;overflow:auto;padding:14px 20px 60px}
.tocgroup{margin-bottom:10px}
.toch{font-size:12px;color:var(--muted);font-weight:600;margin:6px 0 3px}
.toci{display:block;font-size:12px;color:#33415c;text-decoration:none;padding:3px 6px;
  border-radius:5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.toci:hover{background:#eef3f8;color:var(--accent)}
.toci.on{background:#e3edf8;color:var(--accent);font-weight:600}
.toci .t{color:#8a94a0;margin-left:4px;font-size:11px}
.f{border:1px dashed #cfd8e3;border-radius:6px;padding:3px 5px;margin:2px 0;
  background:#fff;transition:border-color .12s,background .12s}
.f:hover{border-color:#9db8d2;background:#fcfdff}
.f-hint{display:none;font-size:10.5px;color:#8a94a0;margin-bottom:2px;letter-spacing:.04em}
.f-view{white-space:pre-line;min-height:1.5em}
.f-view:empty::before{content:"（空，点击编辑）";color:#bbb}
.f .ed{display:none}
.f.editing{border-color:var(--accent);background:#fff}
.f.editing .f-hint{display:block}
.f.editing .f-view{display:none}
.f.editing .ed{display:block;width:100%}
body:not(.editing) .side,body:not(.editing) .activity{display:none}
.bar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:12px 0 18px}
input[type=search],select{font:inherit;padding:5px 9px;border:1px solid var(--line);border-radius:6px;background:#fff;color:var(--ink)}
input[type=search]{width:260px}
.count{font-size:12px;color:var(--muted);margin-left:auto}
article{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin:0 0 14px}
article h2{margin:0 0 8px;font-size:15px;font-weight:600;display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.tag{font-weight:400;font-size:11px;color:var(--accent);background:#eaf1f8;border-radius:4px;padding:1px 6px}
.stem{white-space:pre-line;margin:6px 0 8px}
ol.options{margin:4px 0 10px;padding-left:0;list-style:none}
ol.options li{margin:2px 0;padding-left:1.6em;text-indent:-1.6em}
.key{display:inline-block;width:1.4em;color:var(--muted)}
.figs{display:flex;flex-wrap:wrap;gap:12px;margin:10px 0}
figure{margin:0;max-width:340px}
figure img{max-width:100%;border:1px solid var(--line);border-radius:6px;background:#fff}
figcaption{font-size:12px;color:var(--muted);margin-top:4px}
.sub{font-size:14px;margin:8px 0 2px;color:#2c3745}
table{border-collapse:collapse;width:100%;margin:10px 0 2px;font-size:13px}
th,td{border-bottom:1px solid var(--line);padding:5px 8px;text-align:left;vertical-align:top}
th{color:var(--muted);font-weight:500;font-size:12px;background:#fafbfc}
td.ans{font-weight:600;color:#1d6b3f;white-space:nowrap}
td.rule{color:#48525f}
details summary{cursor:pointer;color:var(--accent);font-size:12px}
.empty{color:var(--muted);text-align:center;padding:60px 0}
textarea.ed,input.ed{width:100%;font:inherit;color:var(--ink);background:#fffdf6;border:1px solid #e6d9b8;border-radius:6px;padding:5px 7px}
textarea.ed{resize:vertical;line-height:1.6}
input.ed{padding:3px 6px}
td input.ed{min-width:90px;max-width:160px}
input.ed.opt{width:100%}
.subwrap{display:flex;gap:6px;margin:6px 0;align-items:flex-start}
.subno{flex:0 0 auto;color:#2c3745;line-height:1.9}
textarea.ed.sub{flex:1;min-height:38px}
td.rule textarea.ed{min-width:200px;min-height:34px}
td.rule{width:46%}
body.locked textarea.ed,body.locked input.ed{background:#f2f3f5;border-color:var(--line);pointer-events:none}
#lockbar{display:none;margin:10px 0 0;padding:9px 12px;border-radius:8px;background:#fdf3e3;
  border:1px solid #f0d9b5;color:#7a4b12;font-size:13px}
.capwrap{position:relative}
.up{display:inline-block;margin-top:4px;font-size:11px;color:var(--accent);cursor:pointer;
  border:1px dashed #c9d4de;border-radius:4px;padding:1px 7px}
.up:hover{border-color:var(--accent)}
body.locked #lockbar{display:block}
.p-head{display:flex;align-items:baseline;gap:8px;margin:0 0 4px}
.p-head h3{margin:0;font-size:14px}
.p-head span{font-size:12px;color:var(--muted)}
#plist{list-style:none;margin:10px 0;padding:0}
#plist li{border:1px solid var(--line);border-radius:8px;padding:8px 9px;margin:0 0 8px;font-size:12px}
.p-where{color:#2c3745;font-weight:600;margin-bottom:3px}
.p-diff{color:var(--muted);word-break:break-all}
.p-diff b{color:#1d6b3f;font-weight:600}
.p-del{float:right;border:0;background:none;color:#a33;cursor:pointer;font-size:12px}
#export{width:100%;font:inherit;font-weight:600;padding:9px 10px;border:0;border-radius:8px;
  background:var(--accent);color:#fff;cursor:pointer}
#export:disabled{background:#c7d0d8;cursor:not-allowed}
.p-tip{color:var(--muted);font-size:11px;line-height:1.7;margin-top:10px}
.qbody{display:flex;gap:16px;align-items:flex-start}
.qbody.expanded .qmain,.qbody.expanded .qside{max-height:none;overflow:visible}
.qmain{flex:1 1 58%;min-width:0;max-height:64vh;overflow:auto;padding-right:10px}
.qside{flex:1 1 42%;min-width:0;max-height:64vh;overflow:auto;padding-left:14px;
  border-left:1px dashed var(--line)}
.fld{margin:0 0 12px}
.flabel{font-size:12px;color:var(--muted);margin:0 0 4px}
.pvwrap{margin-top:6px}
.pvlabel{font-size:10px;color:#8a94a0;letter-spacing:.08em;margin-bottom:2px}
.pv{border:1px dashed #dbe2ef;border-radius:6px;padding:6px 8px;
  background:#fcfdff;font-size:13px;white-space:pre-line}
.pv:empty{display:none}
.options.opts li{display:flex;gap:8px;align-items:flex-start;text-indent:0;padding-left:0}
.options.opts .key{flex:0 0 1.2em;width:auto;line-height:1.9}
.options.opts input.ed{flex:1}
.subcard{border:1px solid var(--line);border-radius:8px;padding:8px;margin:0 0 10px;background:#fcfcfd}
.subhead{font-size:12px;color:#2c3745;font-weight:600;margin:2px 0 4px}
.subnote{font-size:11px;color:#8a94a0;margin:6px 0 2px}
.bcard{border:1px solid #e9edf2;border-radius:7px;padding:7px 8px;margin:8px 0 0;background:#fff}
.bhead{display:flex;gap:8px;flex-wrap:wrap;font-size:12px;margin-bottom:4px}
.bhead b{color:#2c3745}
.bhead span{color:var(--muted)}
.blabel{display:block;font-size:11px;color:var(--muted);margin:6px 0 2px}
.afig{margin:0 0 6px}
.afig img{max-width:100%;max-height:190px;border:1px solid var(--line);border-radius:6px}
img.thumb{max-height:52px;max-width:120px;border:1px solid var(--line);border-radius:4px}
.btbl{border-collapse:collapse;width:100%;margin:6px 0 2px;font-size:13px}
.btbl th,.btbl td{border-bottom:1px solid var(--line);padding:4px 6px;text-align:left;vertical-align:top}
.btbl th{color:var(--muted);font-weight:500;font-size:12px;background:#fafbfc}
.expander{margin-left:auto;border:1px solid var(--line);background:#fff;border-radius:5px;
  font-size:11px;padding:1px 7px;cursor:pointer;color:var(--accent);font-weight:400}
.tbl{border-collapse:collapse;margin:6px 0;font-size:13px}
.tbl th,.tbl td{border:1px solid var(--line);padding:3px 8px;text-align:left}
"""

JS = r"""
(function(){
  var CFG=window.__BANKUI__||{};
  var SESSION=CFG.session||'', FP=CFG.fp||'', MODE=CFG.mode||'readonly';
  var LOCK_KEY='bankui:'+SESSION+':locked', DRAFT_KEY='bankui:'+SESSION+':draft';
  var edits={};
  var media={};

  function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
  function brief(s){s=String(s==null?'':s).replace(/\s+/g,' ');return s.length>42?s.slice(0,42)+'…':s;}
  function keyOf(t,f){return [t.year,t.question,t.blank||'',t.figure||'',t.option||'',t.sub||'',f||t.field||''].join('|');}
  function hash(s){var h=2166136261>>>0;for(var i=0;i<s.length;i++){h^=s.charCodeAt(i);h=Math.imul(h,16777619)>>>0;}
    return ('0000000'+h.toString(16)).slice(-8);}
  function b64(buf){var b=new Uint8Array(buf),s='';for(var i=0;i<b.length;i++){s+=String.fromCharCode(b[i]);}
    return btoa(s);}
  function hexOf(buf){return [].map.call(new Uint8Array(buf),function(b){
    return ('0'+b.toString(16)).slice(-2);}).join('');}
  function tbl(seg){
    var rows=seg.split('；').filter(function(x){return x.trim();});
    if(rows.length<2)return '';
    var cells=rows.map(function(r){return r.split(/[｜|]/).map(function(c){return c.trim();});});
    var out='<table class="tbl"><tr>';
    cells[0].forEach(function(c){out+='<th>'+c+'</th>';});out+='</tr>';
    for(var i=1;i<cells.length;i++){
      out+='<tr>';cells[i].forEach(function(c){out+='<td>'+c+'</td>';});out+='</tr>';
    }
    return out+'</table>';
  }
  function rich(text){
    var s=esc(text||'').replace(/\{\}/g,'');
    s=s.replace(/\^\{([^{}]*)\}|\^([0-9+\-]+)/g,function(_,a,b){
      return '<sup>'+(a!==undefined&&a!==null?a:b)+'</sup>';});
    s=s.replace(/_\{([^{}]*)\}/g,function(_,a){return '<sub>'+a+'</sub>';});
    s=s.replace(/([^\w])_([0-9]+)/g,function(_,p,b){return p+'<sub>'+b+'</sub>';});
    s=s.replace(/(?:表：|下表[：:])([^。\n]*(?:｜[^。\n]*)+)/g,
      function(m,g){return tbl(g)||m;});
    s=s.replace(/(序号｜[^。\n]*；[^。\n]*)/g,
      function(m,g){return g.indexOf('\n')>=0?m:(tbl(g)||m);});
    return s;
  }
  function pvOf(k){
    return document.querySelector('[data-fkey="'+k.replace(/(["\\])/g,'\\$1')+'"]');
  }
  function openField(f){
    if(document.body.classList.contains('locked'))return;
    var cur=document.querySelector('.f.editing');
    if(cur&&cur!==f)closeField(cur);
    f.classList.add('editing');
    var ctl=f.querySelector('.ed');
    if(ctl){
      if(ctl.dataset.init!=='1'){ctl.value=ctl.getAttribute('data-old')||'';ctl.dataset.init='1';}
      autoGrow(ctl);
      try{ctl.focus();}catch(e){}
    }
  }
  function closeField(f){
    f.classList.remove('editing');
    var ctl=f.querySelector('.ed'), view=f.querySelector('.f-view');
    if(!ctl||!view)return;
    var v=ctl.value;
    view.innerHTML=(ctl.tagName==='TEXTAREA')?rich(v):esc(v);
  }
  function autoGrow(el){
    if(!el||el.tagName!=='TEXTAREA')return;
    el.style.height='auto';
    el.style.height=(el.scrollHeight+2)+'px';
  }
  function growAll(){
    var tas=document.querySelectorAll('textarea.ed');
    for(var i=0;i<tas.length;i++)autoGrow(tas[i]);
  }
  function hash(s){var h=2166136261>>>0;for(var i=0;i<s.length;i++){h^=s.charCodeAt(i);h=Math.imul(h,16777619)>>>0;}
    return ('0000000'+h.toString(16)).slice(-8);}
  function metaOf(el){
    var t={year:el.getAttribute('data-year'),question:el.getAttribute('data-question')};
    ['blank','figure','option','sub'].forEach(function(k){
      var v=el.getAttribute('data-'+k);
      if(v)t[k]=v;
    });
    return {target:t,field:el.getAttribute('data-field'),old:el.getAttribute('data-old')||''};
  }
  function where(e){
    var t=e.target;
    if(e.field==='caption')return t.year+' 第 '+t.question+' 题 图注';
    if(e.field==='figure')return t.year+' 第 '+t.question+' 题 换图';
    if(e.field==='option')return t.year+' 第 '+t.question+' 题 选项 '+t.option;
    if(e.field==='sub')return t.year+' 第 '+t.question+' 题 小问（'+t.sub+'）';
    if(e.field==='stem')return t.year+' 第 '+t.question+' 题 题干';
    return t.year+' 第 '+t.question+' 题 '+t.blank+' '+({answer:'答案',rule:'解析'}[e.field]||e.field);
  }
  function isLocked(){try{return localStorage.getItem(LOCK_KEY)==='1';}catch(e){return false;}}
  function setLocked(){try{localStorage.setItem(LOCK_KEY,'1');localStorage.removeItem(DRAFT_KEY);}catch(e){}}
  function saveDraft(){
    var keep={};
    Object.keys(edits).forEach(function(k){if(edits[k].field!=='figure')keep[k]=edits[k];});
    try{localStorage.setItem(DRAFT_KEY,JSON.stringify(keep));}catch(e){}
  }

  var plist=document.getElementById('plist'), pcount=document.getElementById('pcount');
  var exportBtn=document.getElementById('export'), lockbar=document.getElementById('lockbar');

  function renderPanel(){
    if(!plist)return;
    var keys=Object.keys(edits);
    pcount.textContent=keys.length+' 条';
    exportBtn.disabled=keys.length===0;
    var badge=document.getElementById('diffbadge');
    if(badge){badge.textContent=keys.length;badge.hidden=keys.length===0;}
    plist.innerHTML='';
    keys.sort().forEach(function(k){
      var e=edits[k], li=document.createElement('li');
      li.innerHTML='<button class="p-del" data-k="'+esc(k)+'">撤销</button>'+
        '<div class="p-where">'+esc(where(e))+'</div>'+
        '<div class="p-diff">'+esc(brief(e.old))+' → <b>'+esc(brief(e.new))+'</b></div>';
      plist.appendChild(li);
    });
  }

  function drop(k){var e=edits[k];if(e&&e.field==='figure')delete media[e.new];delete edits[k];}
  function onChange(ev){
    var el=ev.target;
    if(!el||!el.classList||!el.classList.contains('ed'))return;
    if(document.body.classList.contains('locked'))return;
    var m=metaOf(el), k=keyOf(m.target,m.field), v=el.value;
    if(v===m.old){drop(k);}
    else{edits[k]={edit_id:hash(k+'\u0001'+m.old+'\u0001'+v),target:m.target,field:m.field,
      old:m.old,new:v};}
    if(m.field==='stem'||m.field==='sub'){
      var f=pvOf(k); if(f){var view=f.querySelector('.f-view'); if(view)view.innerHTML=rich(v);}
    }
    autoGrow(el);
    saveDraft(); renderPanel();
  }
  function onFigure(ev){
    var el=ev.target;
    if(!el||!el.classList||!el.classList.contains('figup'))return false;
    if(document.body.classList.contains('locked'))return true;
    var file=el.files&&el.files[0]; if(!file)return true;
    if(!(window.crypto&&window.crypto.subtle)){
      alert('当前浏览器不支持内容校验，请用 Chrome 或 Edge 打开这个页面');return true;
    }
    var reader=new FileReader();
    reader.onload=function(){
      window.crypto.subtle.digest('SHA-256',reader.result).then(function(d){
        var h=hexOf(d), ext=(file.name.split('.').pop()||'png').toLowerCase();
        if(['jpg','jpeg','png','webp'].indexOf(ext)<0)ext='png';
        var name=h+'.'+ext;
        var t={year:el.getAttribute('data-year'),question:el.getAttribute('data-question'),
               figure:el.getAttribute('data-figure')};
        var k=keyOf(t,'figure'), data=b64(reader.result);
        media[name]={name:name,role:'figure',data:data};
        edits[k]={edit_id:hash(k+'\u0001'+el.getAttribute('data-old')+'\u0001'+name),
                  target:t,field:'figure',old:el.getAttribute('data-old'),new:name};
        var img=el.closest('figure').querySelector('img');
        if(img)img.src='data:image/'+(ext==='jpg'?'jpeg':ext)+';base64,'+data;
        saveDraft(); renderPanel();
      }).catch(function(){alert('读图失败，换一张试试');});
    };
    reader.readAsArrayBuffer(file);
    return true;
  }

  function restoreDraft(){
    if(!MODE||MODE!=='edit'||isLocked())return;
    var raw=null; try{raw=localStorage.getItem(DRAFT_KEY);}catch(e){}
    if(!raw)return;
    try{edits=JSON.parse(raw)||{};}catch(e){edits={};return;}
    Object.keys(edits).forEach(function(k){
      var e=edits[k], el=null, all=document.querySelectorAll('.ed');
      for(var i=0;i<all.length;i++){
        if(all[i].getAttribute('data-key')===k){el=all[i];break;}
      }
      if(el){
        el.value=e.new; el.dataset.init='1';
        var f=el.closest('.f');
        if(f){var vw=f.querySelector('.f-view'); if(vw)vw.innerHTML=rich(e.new);}
      }
    });
    renderPanel();
  }

  function doExport(){
    var now=new Date();
    var patch={kind:'bank-patch',version:1,session_id:SESSION,base_fingerprint:FP,
      created:now.toISOString(),scope:{filter:CFG.filter||''},
      edits:Object.keys(edits).sort().map(function(k){return edits[k];}),
      media:Object.keys(media).sort().map(function(k){return media[k];})};
    var name='bank-patch-'+SESSION+'-'+now.toISOString().slice(0,19).replace(/[:T]/g,'')+'.bankpatch';
    var blob=new Blob([JSON.stringify(patch,null,2)],{type:'application/json'});
    var a=document.createElement('a');
    a.href=URL.createObjectURL(blob); a.download=name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function(){URL.revokeObjectURL(a.href);},2000);
    setLocked();
    document.body.classList.add('locked');
    lockbar.textContent='已导出 '+Object.keys(edits).length+' 处修改，页面已锁定。'+
      '把下载的文件交给 agent，等它重新生成这一页。';
    exportBtn.disabled=true;
  }

  function applyLockState(){
    if(!isLocked())return;
    document.body.classList.add('locked');
    if(lockbar)lockbar.textContent='这个页面已经提交过，不能再改。'+
      '请等 agent 重新生成后再打开。';
    if(exportBtn)exportBtn.disabled=true;
  }

  document.addEventListener('input',onChange);
  document.addEventListener('change',function(ev){if(onFigure(ev))return;onChange(ev);});
  if(plist)plist.addEventListener('click',function(ev){
    var b=ev.target.closest('.p-del'); if(!b)return;
    var k=b.getAttribute('data-k'); drop(k);
    var all=document.querySelectorAll('.ed'), el=null;
    for(var i=0;i<all.length;i++){
      if(all[i].getAttribute('data-key')===k){el=all[i];break;}
    }
    if(el){
      el.value=el.getAttribute('data-old')||'';
      el.dataset.init='1';
      var f=el.closest('.f');
      if(f){var vw=f.querySelector('.f-view'); if(vw)vw.innerHTML=rich(el.value);}
    }
    saveDraft(); renderPanel();
  });
  if(exportBtn)exportBtn.addEventListener('click',function(){
    if(Object.keys(edits).length===0)return;
    if(!confirm('导出 '+Object.keys(edits).length+' 处修改？导出后这一页会锁定，不能再改。'))return;
    doExport();
  });
  window.addEventListener('beforeunload',function(ev){
    if(document.body.classList.contains('locked'))return;
    if(Object.keys(edits).length===0)return;
    ev.preventDefault(); ev.returnValue='还有未导出的修改';
    return ev.returnValue;
  });

  // 筛选
  var cards=[].slice.call(document.querySelectorAll('article.q'));
  var search=document.getElementById('search');
  var year=document.getElementById('year');
  var topic=document.getElementById('topic');
  var count=document.getElementById('count');
  function filter(){
    var s=(search.value||'').trim().toLowerCase();
    var y=year.value, t=topic.value, shown=0;
    cards.forEach(function(c){
      var okS=!s||c.getAttribute('data-text').indexOf(s)>=0;
      var okY=!y||c.getAttribute('data-year')===y;
      var okT=!t||c.getAttribute('data-topics').split(' ').indexOf(t)>=0;
      var ok=okS&&okY&&okT;
      c.hidden=!ok; if(ok)shown++;
    });
    count.textContent=shown+' / '+cards.length+' 题';
  }
  search.addEventListener('input',filter);
  year.addEventListener('change',filter);
  topic.addEventListener('change',filter);

  applyLockState(); restoreDraft(); growAll(); filter(); renderPanel();

  document.addEventListener('click',function(ev){
    var exp=ev.target.closest?ev.target.closest('.expander'):null;
    if(exp){
      var art=exp.closest('article'), body=art?art.querySelector('.qbody'):null;
      if(body){
        body.classList.toggle('expanded');
        exp.textContent=body.classList.contains('expanded')?'收起':'展开';
      }
      return;
    }
    var f=ev.target.closest?ev.target.closest('.f'):null;
    if(f){
      if(!f.classList.contains('editing')&&!ev.target.classList.contains('ed'))openField(f);
      return;
    }
    var cur=document.querySelector('.f.editing');
    if(cur)closeField(cur);
  });
  document.addEventListener('keydown',function(ev){
    if(ev.key!=='Escape')return;
    var cur=document.querySelector('.f.editing');
    if(cur){ev.preventDefault();closeField(cur);}
  });

  // 左侧图标栏切换功能区
  var acts=[].slice.call(document.querySelectorAll('.act'));
  acts.forEach(function(b){
    b.addEventListener('click',function(){
      var p=b.getAttribute('data-panel');
      acts.forEach(function(x){x.classList.toggle('on',x===b);});
      ['pending','toc'].forEach(function(k){
        var el=document.getElementById('panel-'+k);
        if(el)el.hidden=(k!==p);
      });
    });
  });
  // 目录跳转
  [].slice.call(document.querySelectorAll('.toci')).forEach(function(a){
    a.addEventListener('click',function(ev){
      ev.preventDefault();
      var t=document.getElementById(a.getAttribute('data-target'));
      if(t)t.scrollIntoView({block:'start'});
    });
  });

  // 目录跟踪当前所在题
  var tocLinks=[].slice.call(document.querySelectorAll('.toci'));
  var tocPanel=document.getElementById('panel-toc');
  var mainEl=document.querySelector('main');
  function spy(){
    if(!mainEl)return;
    var top=mainEl.getBoundingClientRect().top+80, active=null;
    var blocks=document.querySelectorAll('article.q');
    for(var i=0;i<blocks.length;i++){
      if(blocks[i].getBoundingClientRect().top<=top)active=blocks[i].id;
    }
    var cur=null;
    tocLinks.forEach(function(a){
      var on=a.getAttribute('data-target')===active;
      a.classList.toggle('on',on);
      if(on)cur=a;
    });
    if(cur&&tocPanel&&!tocPanel.hidden){
      var t=cur.offsetTop, h=tocPanel.clientHeight;
      if(t<tocPanel.scrollTop||t>tocPanel.scrollTop+h-32)tocPanel.scrollTop=t-h/2;
    }
  }
  if(mainEl)mainEl.addEventListener('scroll',function(){window.requestAnimationFrame(spy);});
  spy();

  function setHeaderHeight(){
    var h=document.querySelector('header');
    if(!h)return;
    var hh=h.offsetHeight;
    document.documentElement.style.setProperty('--hh',hh+'px');
    var app=document.querySelector('.app');
    if(app)app.style.marginTop=hh+'px';
  }
  window.addEventListener('resize',setHeaderHeight);
  if(window.ResizeObserver){
    new ResizeObserver(setHeaderHeight).observe(document.querySelector('header'));
  }
  setHeaderHeight();
})();
"""


def _key(year: str, no: str, blank: str = "", figure: str = "", field: str = "",
         option: str = "", sub: str = "") -> str:
    return "|".join([year, no, blank, figure, option, sub, field])


def render_card(q: dict, topics: dict[str, dict], edit: bool) -> str:
    e = escape_html

    def tlabel(t: str) -> str:
        return f"{t} {topics[t]['name']}" if t in topics else t

    def field(key: str, view: str, control: str) -> str:
        """虚线框 + 渲染态 + 编辑态：点一下变编辑框，Esc 回到渲染态。"""
        return (f'<div class="f" data-fkey="{e(key)}">'
                '<div class="f-hint">按 Esc 返回预览</div>'
                f'<div class="f-view">{view}</div>{control}</div>')

    year, no = q["year"], q["no"]
    blanks = q["blanks"]
    topic_ids = sorted({b["topic"] for b in blanks if b["topic"]})
    blob = q["stem"] + " ".join(o["text"] for o in q["options"]) \
        + " ".join(s["text"] for s in q["subs"]) \
        + " ".join(b["answer"] + b["rule"] + b["prompt"] for b in blanks)
    head = [
        f'<span class="no">第 {e(no)} 题</span>',
        f'<span class="tag">{e(KIND_CN.get(q["type"], q["type"] or "题目"))}</span>',
        f'<span class="tag">{e(q["points"])} 分</span>',
        f'<span class="tag">{e(year)}</span>',
    ]
    head += [f'<span class="tag">{e(tlabel(t))}</span>' for t in topic_ids]
    if edit:
        head.append('<button class="expander" type="button">展开</button>')

    def figure_html(f: dict) -> str:
        if f["missing"]:
            return f'<figure><figcaption>缺图：{e(f["file"])}</figcaption></figure>'
        if not edit:
            cap = f'<figcaption>{e(f["caption"])}</figcaption>' if f["caption"] else ""
            return f'<figure><img src="{f["data"]}" alt="{e(f["file"])}">{cap}</figure>'
        k = _key(year, no, figure=f["file"], field="caption")
        up = ""
        if f.get("sha256"):
            up = (f'<label class="up">换图<input type="file" class="figup" accept="image/*" '
                  f'data-year="{e(year)}" data-question="{e(no)}" '
                  f'data-figure="{e(f["file"])}" data-old="{e(f["sha256"])}" hidden></label>')
        return (f'<figure><img src="{f["data"]}" alt="{e(f["file"])}">'
                f'<div class="capwrap">'
                + field(k, e(f["caption"]) or "（无图注）",
                        f'<textarea class="ed" data-key="{e(k)}" '
                        f'data-year="{e(year)}" data-question="{e(no)}" '
                        f'data-figure="{e(f["file"])}" data-field="caption" '
                        f'data-old="{e(f["caption"])}" rows="2"></textarea>')
                + f'{up}</div></figure>')

    def figs_html(items: list[dict]) -> str:
        if not items:
            return ""
        return f'<div class="figs">{"".join(figure_html(f) for f in items)}</div>'

    def opts_html(items: list[dict], with_blank_note: str = "") -> str:
        if not items:
            return ""
        lis = []
        for o in items:
            if edit:
                ok = _key(year, no, field="option", option=o["key"])
                lis.append(
                    f'<li><span class="key">{e(o["key"])}</span>'
                    + field(ok, rich(o["text"]),
                            f'<input class="ed opt" data-key="{e(ok)}" data-year="{e(year)}" '
                            f'data-question="{e(no)}" data-option="{e(o["key"])}" '
                            f'data-field="option" data-old="{e(o["text"])}">')
                    + "</li>")
            else:
                lis.append(f'<li><span class="key">{e(o["key"])}</span>{rich(o["text"])}</li>')
        note = f'<div class="subnote">{e(with_blank_note)}</div>' if with_blank_note else ""
        return f'{note}<ol class="options{" opts" if edit else ""}">{"".join(lis)}</ol>'

    def blank_card(b: dict) -> str:
        parts = [f'<div class="bcard"><div class="bhead"><b>空 {e(b["id"])}</b>'
                 f'<span>{e(b["points"])} 分</span>'
                 f'<span>{e(tlabel(b["topic"]))}</span></div>']
        af = b.get("answerFigure")
        if af:
            ck = _key(year, no, figure=af["file"], field="caption")
            cap = field(ck, e(af["caption"]) or "（无图注）",
                        f'<textarea class="ed" data-key="{e(ck)}" data-year="{e(year)}" '
                        f'data-question="{e(no)}" data-figure="{e(af["file"])}" '
                        f'data-field="caption" data-old="{e(af["caption"])}" rows="2">'
                        f'</textarea>')
            parts.append(f'<figure class="afig"><img src="{af["data"]}" alt="参考答案图">'
                         f'{cap}</figure>')
        k = _key(year, no, b["id"], field="answer")
        parts.append(
            f'<label class="blabel">{"答案文字" if af else "答案"}</label>'
            + field(k, rich(b["answer"]),
                    f'<input class="ed" data-key="{e(k)}" data-year="{e(year)}" '
                    f'data-question="{e(no)}" data-blank="{e(b["id"])}" data-field="answer" '
                    f'data-old="{e(b["answer"])}">'))
        rk = _key(year, no, b["id"], field="rule")
        parts.append(
            f'<label class="blabel">解析</label>'
            + field(rk, rich(b["rule"]),
                    f'<textarea class="ed rule" data-key="{e(rk)}" data-year="{e(year)}" '
                    f'data-question="{e(no)}" data-blank="{e(b["id"])}" data-field="rule" '
                    f'data-old="{e(b["rule"])}" rows="3"></textarea>')
            + "</div>")
        return "".join(parts)

    blanks_by_sub: dict[str, list[dict]] = {}
    for b in blanks:
        blanks_by_sub.setdefault(b["sub"], []).append(b)
    sub_nos = {s["no"] for s in q["subs"]}
    leftovers = [b for b in blanks if b["sub"] not in sub_nos]

    if not edit:
        flow = [f'<div class="stem">{rich(q["stem"])}</div>', figs_html(q["figures"])]
        shared = [o for o in q["options"] if not o["sub"]]
        flow.append(opts_html(shared))
        for s in q["subs"]:
            flow.append(f'<div class="subhead">小问（{e(s["no"])}）</div>')
            flow.append(f'<div class="sub">{rich(s["text"])}</div>')
            flow.append(figs_html(s["figures"]))
            flow.append(opts_html([o for o in q["options"] if o["sub"] == s["no"]]))
            rows = blanks_by_sub.get(s["no"]) or []
            if rows:
                flow.append(_blanks_table(rows, tlabel, edit=False))
        if leftovers:
            flow.append('<div class="subhead">其他空</div>')
            flow.append(_blanks_table(leftovers, tlabel, edit=False))
        body = "".join(x for x in flow if x)
    else:
        left = []
        sk = _key(year, no, field="stem")
        left.append(
            '<div class="fld"><div class="flabel">题干（整题共用材料）</div>'
            + field(sk, rich(q["stem"]),
                    f'<textarea class="ed stemed" data-key="{e(sk)}" data-year="{e(year)}" '
                    f'data-question="{e(no)}" data-field="stem" '
                    f'data-old="{e(q["stem"])}" rows="3"></textarea>')
            + "</div>")
        if q["figures"]:
            left.append(f'<div class="fld"><div class="flabel">整题共用图</div>'
                        f'{figs_html(q["figures"])}</div>')
        shared = [o for o in q["options"] if not o["sub"]]
        if shared:
            left.append(f'<div class="fld"><div class="flabel">整题共用选项</div>'
                        f'{opts_html(shared)}</div>')

        right = []
        for s in q["subs"]:
            sub_opts = [o for o in q["options"] if o["sub"] == s["no"]]
            ssk = _key(year, no, field="sub", sub=s["no"])
            right.append(f'<div class="subcard"><div class="subhead">小问（{e(s["no"])}）</div>'
                         + field(ssk, rich(s["text"]),
                                 f'<textarea class="ed sub" data-key="{e(ssk)}" '
                                 f'data-year="{e(year)}" data-question="{e(no)}" '
                                 f'data-sub="{e(s["no"])}" data-field="sub" '
                                 f'data-old="{e(s["text"])}" rows="2"></textarea>'))
            if s["figures"]:
                right.append(f'<div class="fld">{figs_html(s["figures"])}</div>')
            if sub_opts:
                right.append(opts_html(sub_opts, "本小问选项"))
            for b in blanks_by_sub.get(s["no"]) or []:
                right.append(blank_card(b))
            right.append('</div>')
        if leftovers:
            right.append('<div class="subcard"><div class="subhead">其他空</div>')
            for b in leftovers:
                right.append(blank_card(b))
            right.append('</div>')
        body = ('<div class="qbody"><div class="qmain">' + "".join(left)
                + '</div><div class="qside">' + "".join(right) + "</div></div>")

    return (
        f'<article class="q" id="q-{e(year)}-{e(no)}" data-year="{e(year)}" '
        f'data-topics="{e(" ".join(topic_ids))}" data-text="{e(blob.lower())}">'
        f'<h2>{"".join(head)}</h2>{body}</article>')


def _blanks_table(rows: list[dict], tlabel, edit: bool = False) -> str:
    e = escape_html
    body = []
    for b in rows:
        af = b.get("answerFigure")
        ans = (f'<img class="thumb" src="{af["data"]}" alt="答案图">' if af
               else rich(b["answer"]))
        body.append(
            "<tr>"
            f'<td>{e(b["id"])}</td>'
            f'<td class="ans">{ans}</td>'
            f'<td>{e(tlabel(b["topic"]))}</td>'
            f'<td class="rule">{rich(b["rule"])}</td>'
            "</tr>")
    return ("<table class=\"btbl\"><thead><tr><th>空</th><th>答案</th>"
            "<th>考点</th><th>解析</th></tr></thead><tbody>"
            + "".join(body) + "</tbody></table>")


def render_page(bank: Path, snap: dict, args, session: str) -> str:
    edit = args.mode == "edit"
    topics = load_topics()
    cards = [render_card(q, topics, edit) for q in snap["questions"]]
    all_topics = sorted({b["topic"] for q in snap["questions"] for b in q["blanks"] if b["topic"]})
    year_opts = "".join(f'<option value="{escape_html(y)}">{escape_html(y)}</option>'
                        for y in snap["years"])

    def topic_label(t: str) -> str:
        return f"{t} {topics[t]['name']}" if t in topics else t

    topic_opts = "".join(f'<option value="{escape_html(t)}">{escape_html(topic_label(t))}</option>'
                         for t in all_topics)
    warn = ""
    if snap["figure_bytes"] > MAX_INLINE:
        warn = (f'<span class="chip" style="color:#a33">图片 {snap["figure_bytes"] / 1048576:.1f} MB，'
                f'建议缩小筛选范围</span>')
    label = bank.parent.name if bank.name == "bank" else bank.name
    title = args.title or (f'题库编辑 · {label}' if edit else f'题库浏览 · {label}')
    meta = [
        f'<span class="chip">快照 {escape_html(snap["generated"][:19].replace("T", " "))}</span>',
        f'<span class="chip">指纹 {escape_html(snap["fingerprint"])}</span>',
        f'<span class="chip">{len(snap["questions"])} 题</span>',
        f'<span class="chip">'
        f'{sum(len(q["blanks"]) for q in snap["questions"])} 空</span>',
    ]
    if args.filter:
        meta.insert(1, f'<span class="chip">筛选 {escape_html(args.filter)}</span>')
    if edit:
        meta.append(f'<span class="chip">会话 {escape_html(session)}</span>')
    if args.student:
        meta.insert(0, '<span class="chip" style="color:#a33">含学生数据，请勿外传</span>')

    cfg = json.dumps({"session": session, "fp": snap["fingerprint"],
                      "mode": args.mode, "filter": args.filter}, ensure_ascii=False)

    # 目录：按年份分组，点一条滚到那道题
    toc = []
    for y in snap["years"]:
        qs = [q for q in snap["questions"] if q["year"] == y]
        if not qs:
            continue
        items = "".join(
            f'<a class="toci" href="#q-{escape_html(y)}-{escape_html(q["no"])}" '
            f'data-target="q-{escape_html(y)}-{escape_html(q["no"])}">'
            f'第 {escape_html(q["no"])} 题<span class="t">'
            f'{escape_html(KIND_CN.get(q["type"], q["type"] or ""))}</span></a>'
            for q in qs)
        toc.append(f'<div class="tocgroup"><div class="toch">{escape_html(y)}</div>{items}</div>')

    pending = (
        '<div class="p-head"><h3>待提交</h3><span id="pcount">0 条</span></div>'
        '<ul id="plist"></ul>'
        '<button id="export" disabled>导出 .bankpatch</button>'
        '<div class="p-tip">导出后这一页会锁定，不能再改。把下载的文件交给 agent，'
        '它会在题库副本上校验、跑闸门，通过后落盘，并重新生成这一页。</div>')

    nav = (
        '<nav class="activity">'
        '<button class="act on" data-panel="toc" title="目录">'
        '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="1.8"><path d="M4 6h16M4 12h16M4 18h10"/></svg>'
        '</button>'
        '<button class="act" data-panel="pending" title="待提交">'
        '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="1.8"><path d="M9 4h6M7 6h10v14H7z"/><path d="M9 10h6M9 14h6M9 18h3"/></svg>'
        '<span class="badge" id="diffbadge" hidden>0</span>'
        '</button></nav>'
    ) if edit else ""

    panels = (
        f'<aside class="side" id="panel-toc">{"".join(toc)}</aside>'
        f'<aside class="side" id="panel-pending" hidden>{pending}</aside>'
    ) if edit else ""

    return (
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
        f'<title>{escape_html(title)}</title>'
        f'<meta name="bank-fingerprint" content="{escape_html(snap["fingerprint"])}">'
        f'<meta name="bank-session" content="{escape_html(session)}">'
        f'<style>{CSS}</style></head>'
        f'<body class="{"editing" if edit else ""}">'
        f'<header><h1>{escape_html(title)}</h1>'
        f'<div class="meta">{"".join(meta)}{warn}</div>'
        '<div id="lockbar"></div></header>'
        '<div class="app">' + nav + panels +
        '<main><div class="bar">'
        '<input id="search" type="search" placeholder="搜题干、答案、解析">'
        f'<select id="year"><option value="">全部年份</option>{year_opts}</select>'
        f'<select id="topic"><option value="">全部考点</option>{topic_opts}</select>'
        '<span class="count" id="count"></span></div>'
        f'<div id="list">{"".join(cards) or "<p class=empty>没有符合条件的题目</p>"}</div>'
        '</main></div>'
        f'<script>window.__BANKUI__={cfg};</script>'
        f'<script>{JS}</script></body></html>')


def new_session() -> str:
    return time.strftime("b-%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]


def touch_state(bank: Path, session: str, phase: str, page: Path, snapshot_id: str) -> Path:
    """更新 `_ui/state.json`，保留已有的落盘记录。agent 换会话时靠它接手。"""
    path = bp.ui_dir(bank) / "state.json"
    state = {}
    if path.is_file():
        try:
            state = read_json(path)
        except Exception:  # noqa: BLE001
            state = {}
    state.update({
        "kind": "bank-ui-state", "version": 1, "phase": phase,
        "session_id": session, "snapshot_id": snapshot_id,
        "page": str(page), "updated": now_iso(),
    })
    for key in ("applied_sessions", "applied_edits", "applied_patches"):
        state.setdefault(key, [])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", required=True)
    ap.add_argument("--filter", default="", help="topic=T03,year=2025；多个值用 | 并列")
    ap.add_argument("--student", default="", help="只用于在页头标注学生数据提示")
    ap.add_argument("--mode", default="readonly", choices=["readonly", "edit"])
    ap.add_argument("--out", default="")
    ap.add_argument("--title", default="")
    ap.add_argument("--session", default="", help="编辑模式复用某个 session（重出同一页时用）")
    args = ap.parse_args()

    bank = Path(args.bank).resolve()
    if not bank.is_dir():
        print(f"[失败] 题库目录不存在：{bank}", file=sys.stderr)
        return 2

    filt = parse_filter(args.filter)
    snap = load_snapshot(bank, filt)
    session = new_session() if args.mode == "edit" else ""
    if args.session:
        session = args.session
    out = Path(args.out) if args.out else bp.ui_dir(bank) / (
        "bank-editor.html" if args.mode == "edit" else "bank-view.html")
    out.parent.mkdir(parents=True, exist_ok=True)
    html = render_page(bank, snap, args, session)
    out.write_text(html, encoding="utf-8")
    state_path = touch_state(bank, session, "edit" if args.mode == "edit" else "browse",
                             out, snap["fingerprint"])

    size_mb = len(html.encode("utf-8")) / 1048576
    print(f"[完成] {len(snap['questions'])} 题，{out}")
    print(f"       页面 {size_mb:.1f} MB，图片 {snap['figure_bytes'] / 1048576:.1f} MB")
    print(f"       指纹 {snap['fingerprint']}")
    print(f"       状态 {state_path}")
    if args.mode == "edit":
        print(f"       会话 {session}")
        print("       老师改完点导出，把 .bankpatch 交回来即可")
    if args.filter:
        print(f"       筛选 {args.filter}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
