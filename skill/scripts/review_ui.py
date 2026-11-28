"""生成报告审阅页：每个可改的位置就是一个编辑框，改完导出 `.reviewpatch`。

用法：
  python review_ui.py --batch 工作区/批次/<卷面标识>
  python review_ui.py --batch 工作区/批次/<卷面标识> --students 学生甲,学生乙

能改三样：学生作答（转录）、得分、错因。参考答案只读。截图挂在每题右侧，
大图、固定在视口里，滚到哪都能看见。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import ensure as _ensure_runtime  # noqa: E402

_ensure_runtime()

from lxml import etree  # noqa: E402

import review_store as rs  # noqa: E402
from common import escape_html, find_batch_dir, now_iso  # noqa: E402
from rich_text import rich  # noqa: E402

CSS = """
:root{--ink:#1b2430;--muted:#66707d;--line:#e3e7ec;--bg:#f7f8fa;--card:#fff;
  --accent:#3c6e9a;--hh:76px}
*{box-sizing:border-box}
body{margin:0;font:14px/1.6 "Microsoft YaHei","PingFang SC",system-ui,sans-serif;
  color:var(--ink);background:var(--bg)}
header{position:fixed;top:0;left:0;right:0;z-index:100;background:#fff;
  border-bottom:1px solid var(--line);padding:10px 20px;
  box-shadow:0 2px 6px rgba(20,30,45,.05)}
h1{margin:0 0 4px;font-size:17px;font-weight:600}
.meta{display:flex;flex-wrap:wrap;gap:7px;font-size:12px;color:var(--muted)}
.chip{background:#eef2f6;border-radius:10px;padding:1px 8px;white-space:nowrap}
#lockbar{display:none;margin-top:8px;padding:7px 10px;border-radius:6px;
  background:#fdf3e3;border:1px solid #f0d9b5;color:#7a4b12;font-size:12px}
body.locked #lockbar{display:block}
.app{display:flex;margin-top:var(--hh,72px);
  height:calc(100vh - var(--hh,72px));align-items:stretch}
.activity{width:46px;flex:0 0 46px;background:#eef1f5;border-right:1px solid var(--line);
  display:flex;flex-direction:column;align-items:center;padding:8px 0;gap:4px}
.act{width:34px;height:34px;border:0;border-radius:7px;background:transparent;
  color:#5b6673;cursor:pointer;display:flex;align-items:center;justify-content:center}
.act:hover{background:#e2e7ee}
.act.on{background:#fff;color:var(--accent);box-shadow:0 1px 3px rgba(0,0,0,.08)}
.side{width:300px;flex:0 0 300px;overflow:auto;padding:12px 14px 40px;
  border-right:1px solid var(--line);background:#fff}
.side[hidden]{display:none}
main{flex:1;min-width:0;overflow:auto;padding:12px 18px 60px}
.stuhead{position:sticky;top:0;z-index:14;background:#f7f8fa;
  margin:18px 0 6px;padding:6px 0;height:40px;box-sizing:border-box;
  border-bottom:1px solid var(--line);font-size:15px;font-weight:600;
  display:flex;gap:12px;align-items:baseline}
.stuhead .sub{font-weight:400;font-size:12px;color:var(--muted)}
.tocgroup{margin-bottom:10px}
.toch{font-size:12px;color:var(--muted);font-weight:600;margin:6px 0 3px}
.toci{display:flex;align-items:center;gap:6px;font-size:12px;color:#33415c;
  text-decoration:none;padding:3px 6px;border-radius:5px;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.toci .tname{overflow:hidden;text-overflow:ellipsis}
.tocscore{margin-left:auto;font-size:11px;color:#8a94a0;font-variant-numeric:tabular-nums}
.toci.lv-part .tocscore{color:#b3741a}
.toci.lv-full .tocscore{color:#c0392b;font-weight:600}
.toci.lv-ok .tocscore{color:#2f7d4f}
.toci:hover{background:#eef3f8;color:var(--accent)}
.toci.on{background:#e3edf8;color:var(--accent);font-weight:600}
.f{border:1px dashed #cfd8e3;border-radius:6px;padding:2px 4px;margin:1px 0;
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
.qblock{background:var(--card);border:1px solid var(--line);border-radius:10px;
  padding:10px 12px;margin:0 0 12px}
.qblock h3{margin:0 0 6px;font-size:14px;font-weight:600;display:flex;flex-wrap:wrap;
  gap:8px;align-items:baseline}
.tag{font-weight:400;font-size:11px;color:var(--accent);background:#eaf1f8;
  border-radius:4px;padding:1px 6px}
.qbody{display:flex;gap:14px;align-items:flex-start}
table{width:100%;border-collapse:separate;border-spacing:0;font-size:12.5px;
  table-layout:fixed}
th,td{border-bottom:1px solid var(--line);padding:5px 6px;text-align:left;
  vertical-align:top}
th{background:#fafbfc;color:var(--muted);font-weight:500;position:sticky;
  top:0;z-index:8;box-shadow:inset 0 -1px 0 var(--line)}
.qblock.has-shot th{top:220px}
td.no{white-space:nowrap;color:var(--muted)}
td.ref{max-width:240px;word-break:break-word;color:#2c3745}
td.pts{white-space:nowrap;width:124px}
td.pts .f{white-space:nowrap}
td.pts input.ed.got{width:56px}
.shotbar{position:sticky;top:40px;z-index:13;height:180px;display:flex;
  flex-direction:column;justify-content:center;gap:4px;overflow:hidden;padding:6px;
  background:#fbfcfe;border-bottom:1px solid var(--line);
  box-shadow:0 2px 6px rgba(20,30,45,.05)}
.shotimgs{display:flex;align-items:center;gap:8px;width:100%;overflow-x:auto;
  overflow-y:hidden}
.shotbar img{max-height:166px;max-width:calc(50% - 4px);flex:0 1 auto;
  object-fit:contain;border:1px solid var(--line);border-radius:6px;
  background:#fff;cursor:zoom-in}
.shotbar.has-cap img{max-height:110px}
.drawtag{display:inline-block;font-size:11.5px;color:#7a5b12;background:#fbf3dd;
  border-radius:4px;padding:1px 6px;flex:0 0 auto}
.f-row{display:flex;align-items:flex-start;gap:6px}
.f-row .f-view{flex:1;min-width:0}
#curtain{position:fixed;top:var(--hh,72px);left:var(--mainleft,346px);right:0;
  height:40px;background:#f7f8fa;z-index:12;pointer-events:none}
.badge{position:absolute;right:1px;bottom:1px;min-width:15px;height:15px;border-radius:8px;
  background:#d9534f;color:#fff;font-size:10px;line-height:15px;text-align:center;padding:0 4px}
.badge[hidden]{display:none}
.act{position:relative}
.zero{color:#a33;font-weight:600}
tr.wrong td{background:#fdecec}
tr.wrong td.no{color:#a33;font-weight:600}
tr.wrong td:first-child{box-shadow:inset 3px 0 0 #d9534f}
tr.wrong textarea.ed,tr.wrong input.ed{background:#fff}
textarea.ed,input.ed{width:100%;font:inherit;font-size:12.5px;color:var(--ink);
  background:#fffdf6;border:1px solid #e6d9b8;border-radius:5px;padding:4px 6px}
textarea.ed{resize:vertical;min-height:34px;line-height:1.55}
input.ed.got{width:56px;text-align:center}
body.locked textarea.ed,body.locked input.ed{background:#f2f3f5;border-color:var(--line);
  pointer-events:none}
#lb{position:fixed;inset:0;z-index:60;background:rgba(10,14,18,.9);display:none;
  align-items:center;justify-content:center;cursor:zoom-out}
#lb.on{display:flex}
#lb img{max-width:94vw;max-height:90vh;border-radius:6px}
#panel h3{font-size:13px;margin:0 0 6px}
#pending{list-style:none;margin:0 0 10px;padding:0}
#pending li{border:1px solid var(--line);border-radius:7px;padding:7px 8px;
  margin:0 0 7px;font-size:12px}
.p-where{font-weight:600;margin-bottom:2px}
.p-diff{color:var(--muted);word-break:break-all}
.p-diff b{color:#1d6b3f}
.p-del{float:right;border:0;background:none;color:#a33;cursor:pointer;font-size:12px}
#export{width:100%;padding:8px;border:0;border-radius:7px;background:#2f6b4f;
  color:#fff;font:inherit;font-weight:600;cursor:pointer}
#export:disabled{background:#c7d0d8;cursor:not-allowed}
.tip{font-size:11px;color:var(--muted);line-height:1.7;margin-top:8px}
.tbl{border-collapse:collapse;margin:6px 0;font-size:13px}
.tbl th,.tbl td{border:1px solid var(--line);padding:3px 8px;text-align:left}
@media (max-width:1100px){.side{width:240px;flex-basis:240px}
  .shotwrap{display:none}}
"""

JS = r"""
(function(){
  var CFG=window.__REVIEW__||{};
  var SESSION=CFG.session||'', FP=CFG.fp||'', RUN=CFG.run||'', ROUND=CFG.round||1;
  var LOCK_KEY='review:'+SESSION+':locked', DRAFT_KEY='review:'+SESSION+':draft';
  var edits={};

  function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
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
    s=s.replace(/(?:表：|下表[：:])([^。\n]*(?:｜[^。\n]*)+)/g,function(m,g){return tbl(g)||m;});
    return s;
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
    view.innerHTML=(ctl.getAttribute('data-field')==='got')?esc(v):rich(v);
  }
  function brief(s,n){s=String(s==null?'':s).replace(/\s+/g,' ');
    return s.length>(n||40)?s.slice(0,n||40)+'…':s;}
  function keyOf(stu,bl,f){return stu+'|'+bl+'|'+f;}
  function hash(s){var h=2166136261>>>0;for(var i=0;i<s.length;i++){h^=s.charCodeAt(i);
    h=Math.imul(h,16777619)>>>0;}return ('0000000'+h.toString(16)).slice(-8);}
  function metaOf(el){
    return {student:el.getAttribute('data-student'),blank:el.getAttribute('data-blank'),
            field:el.getAttribute('data-field'),old:el.getAttribute('data-old')||''};
  }
  function whereOf(e){
    var name={text:'学生作答',got:'得分',cause:'错因'}[e.field]||e.field;
    return e.student+' '+e.blank+' '+name;
  }
  function isLocked(){try{return localStorage.getItem(LOCK_KEY)==='1';}catch(e){return false;}}
  function saveDraft(){
    try{localStorage.setItem(DRAFT_KEY,JSON.stringify(edits));}catch(e){}
  }
  function autoGrow(el){
    if(!el||el.tagName!=='TEXTAREA')return;
    el.style.height='auto'; el.style.height=(el.scrollHeight+2)+'px';
  }
  function growAll(){
    var tas=document.querySelectorAll('textarea.ed');
    for(var i=0;i<tas.length;i++)autoGrow(tas[i]);
  }

  function onChange(ev){
    var el=ev.target;
    if(!el||!el.classList||!el.classList.contains('ed'))return;
    if(document.body.classList.contains('locked'))return;
    var m=metaOf(el), k=keyOf(m.student,m.blank,m.field), v=el.value;
    if(v===m.old){delete edits[k];}
    else{edits[k]={edit_id:hash(k+'\u0001'+m.old+'\u0001'+v),student:m.student,
      blank:m.blank,field:m.field,old:m.old,new:v};}
    autoGrow(el); saveDraft(); renderPanel();
  }

  function renderPanel(){
    var list=document.getElementById('pending'), keys=Object.keys(edits);
    list.innerHTML='';
    keys.sort().forEach(function(k){
      var e=edits[k], li=document.createElement('li');
      li.innerHTML='<button class="p-del" data-k="'+esc(k)+'">撤销</button>'+
        '<div class="p-where">'+esc(whereOf(e))+'</div>'+
        '<div class="p-diff">'+esc(brief(e.old))+' → <b>'+esc(brief(e.new))+'</b></div>';
      list.appendChild(li);
    });
    document.getElementById('pcount').textContent=keys.length+' 处待导出';
    document.getElementById('export').disabled=keys.length===0;
    var badge=document.getElementById('diffbadge');
    if(badge){badge.textContent=keys.length;badge.hidden=keys.length===0;}
  }

  function applyLockState(){
    if(!isLocked())return;
    document.body.classList.add('locked');
    document.getElementById('export').disabled=true;
    var n=localStorage.getItem('review:'+SESSION+':count')||'';
    var bar=document.getElementById('lockbar');
    if(bar){
      bar.textContent=(n?'本次已提交 '+n+'：':'本次已经导出过补丁：')
        +'这一页已锁定，刷新不会解锁，改了也不会生效。等 agent 落盘后会重新生成一页。';
    }
  }

  function restoreDraft(){
    if(isLocked())return;
    var raw=null;try{raw=localStorage.getItem(DRAFT_KEY);}catch(e){}
    if(!raw)return;
    try{edits=JSON.parse(raw)||{};}catch(e){edits={};return;}
    Object.keys(edits).forEach(function(k){
      var e=edits[k], el=null, all=document.querySelectorAll('.ed');
      for(var i=0;i<all.length;i++){
        if(all[i].getAttribute('data-k')===k){el=all[i];break;}
      }
      if(el){
        el.value=e.new; el.dataset.init='1';
        var f=el.closest('.f');
        if(f){var vw=f.querySelector('.f-view');
          if(vw)vw.innerHTML=(el.getAttribute('data-field')==='got')?esc(e.new):rich(e.new);}
      }
    });
    renderPanel();
  }

  function doExport(){
    var now=new Date();
    var patch={kind:'review-patch',version:2,session_id:SESSION,base_fingerprint:FP,
      run:RUN,round:ROUND,scope:{students:CFG.students||[]},
      edits:Object.keys(edits).sort().map(function(k){return edits[k];})};
    var blob=new Blob([JSON.stringify(patch,null,2)],{type:'application/json'});
    var a=document.createElement('a');
    a.href=URL.createObjectURL(blob);
    a.download='review-patch-'+SESSION+'.reviewpatch';
    document.body.appendChild(a);a.click();a.remove();
    setTimeout(function(){URL.revokeObjectURL(a.href);},2000);
    try{
      localStorage.setItem(LOCK_KEY,'1');
      localStorage.setItem('review:'+SESSION+':count',Object.keys(edits).length+' 处已提交');
      localStorage.removeItem(DRAFT_KEY);
    }catch(e){}
    document.body.classList.add('locked');
    document.getElementById('lockbar').textContent=
      '已导出 '+Object.keys(edits).length+' 处修改，页面已锁定。把文件交给 agent。';
    document.getElementById('export').disabled=true;
  }

  var lb=document.getElementById('lb'), lbimg=lb?lb.querySelector('img'):null;
  function openLB(src){if(lb){lbimg.src=src;lb.classList.add('on');}}
  function closeLB(){if(lb){lb.classList.remove('on');lbimg.removeAttribute('src');}}

  document.addEventListener('input',onChange);
  document.addEventListener('click',function(ev){
    var t=ev.target;
    var f=t.closest?t.closest('.f'):null;
    if(f){
      if(!f.classList.contains('editing')&&!t.classList.contains('ed'))openField(f);
      return;
    }
    var cur=document.querySelector('.f.editing');
    if(cur)closeField(cur);
    if(t.classList.contains('p-del')){
      var k=t.getAttribute('data-k'); delete edits[k];
      var all=document.querySelectorAll('.ed'), el=null;
      for(var i=0;i<all.length;i++){
        if(all[i].getAttribute('data-k')===k){el=all[i];break;}
      }
      if(el){
        el.value=el.getAttribute('data-old')||'';
        el.dataset.init='1';
        var f2=el.closest('.f');
        if(f2){
          var vw=f2.querySelector('.f-view');
          if(vw)vw.innerHTML=(el.getAttribute('data-field')==='got')
            ? esc(el.getAttribute('data-old')||'') : rich(el.getAttribute('data-old')||'');
        }
      }
      saveDraft();renderPanel();return;}
    if(t.classList.contains('crop')){openLB(t.src);return;}
    if(t===lb||t===lbimg){closeLB();}
  });
  document.addEventListener('keydown',function(ev){
    if(ev.key!=='Escape')return;
    if(lb&&lb.classList.contains('on')){closeLB();return;}
    var cur=document.querySelector('.f.editing');
    if(cur){ev.preventDefault();closeField(cur);}
  });
  document.getElementById('export').addEventListener('click',function(){
    if(Object.keys(edits).length===0)return;
    if(!confirm('导出 '+Object.keys(edits).length+' 处修改？导出后这一页会锁定。'))return;
    doExport();
  });
  window.addEventListener('beforeunload',function(ev){
    if(document.body.classList.contains('locked'))return;
    if(Object.keys(edits).length===0)return;
    ev.preventDefault(); ev.returnValue='还有未导出的修改';
    return ev.returnValue;
  });

  function setHeaderHeight(){
    var h=document.querySelector('header');
    if(!h)return;
    var hh=h.offsetHeight;
    document.documentElement.style.setProperty('--hh',hh+'px');
    var app=document.querySelector('.app');
    if(app)app.style.marginTop=hh+'px';
    var m=document.querySelector('main');
    if(m)document.documentElement.style.setProperty('--mainleft',m.getBoundingClientRect().left+'px');
  }
  var only=document.getElementById('only-wrong');
  function applyFilter(){
    var rows=document.querySelectorAll('tr.row'), shown=0;
    for(var i=0;i<rows.length;i++){
      var r=rows[i], ok=!(only&&only.checked)||r.getAttribute('data-wrong')==='1';
      r.style.display=ok?'':'none'; if(ok)shown++;
    }
    var blocks=document.querySelectorAll('.qblock');
    for(var j=0;j<blocks.length;j++){
      var b=blocks[j], any=b.querySelector('tr.row:not([style*="display: none"])');
      b.style.display=any?'':'none';
    }
    var cnt=document.getElementById('shown');
    if(cnt)cnt.textContent=shown+' / '+rows.length+' 个空';
  }
  if(only)only.addEventListener('change',applyFilter);
  window.addEventListener('resize',setHeaderHeight);

  setHeaderHeight(); applyLockState(); growAll(); applyFilter(); renderPanel();
  if(window.ResizeObserver){
    new ResizeObserver(setHeaderHeight).observe(document.querySelector('header'));
  }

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
  [].slice.call(document.querySelectorAll('.toci')).forEach(function(a){
    a.addEventListener('click',function(ev){
      ev.preventDefault();
      var t2=document.getElementById(a.getAttribute('data-target'));
      if(t2)t2.scrollIntoView({block:'start'});
    });
  });

  // 目录跟踪当前所在题块
  var tocLinks=[].slice.call(document.querySelectorAll('.toci'));
  var tocPanel=document.getElementById('panel-toc');
  var mainEl=document.querySelector('main');
  function spy(){
    if(!mainEl)return;
    var top=mainEl.getBoundingClientRect().top+90, active=null;
    var blocks=document.querySelectorAll('.qblock');
    for(var i=0;i<blocks.length;i++){
      if(blocks[i].getBoundingClientRect().top<=top)active=blocks[i].id;
    }
    var cur=null;
    tocLinks.forEach(function(a){
      var on=a.getAttribute('data-target')===active;
      a.classList.toggle('on',on);
      if(on)cur=a;
    });
    var badge=document.getElementById('curstudent');
    if(badge){
      if(active){
        var rest=active.slice(2), cut=rest.lastIndexOf('-');
        badge.textContent='定位：'+(cut>0?rest.slice(0,cut):rest);
      }else{
        badge.textContent='定位：—';
      }
    }
    if(cur&&tocPanel&&!tocPanel.hidden){
      var t=cur.offsetTop, h=tocPanel.clientHeight;
      if(t<tocPanel.scrollTop||t>tocPanel.scrollTop+h-32)tocPanel.scrollTop=t-h/2;
    }
  }
  if(mainEl)mainEl.addEventListener('scroll',function(){window.requestAnimationFrame(spy);});
  spy();
})();
"""


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_topics() -> dict[str, dict]:
    from bank_ui import load_topics as _load
    return _load()


def load_paper(run_dir: Path) -> dict[str, dict]:
    root = etree.parse(str(run_dir / "01-paper" / "paper.xml")).getroot()
    out = {}
    for q in root.findall("items/question"):
        for b in q.findall("blank"):
            out[b.get("id") or ""] = {
                "question": q.get("no"), "type": q.get("type") or "",
                "topic": b.get("topic") or "",
                "answer": b.findtext("answer") or "", "points": b.get("points") or "",
                "kind": b.get("kind") or "", "prompt": b.get("prompt") or "",
            }
    return out


def block_crops(run_dir: Path, student: str) -> dict[str, list[str]]:
    """答题卡题块截图：同一题跨页会有多张，按页序保留。返回 {块键: [运行内相对路径]}。"""
    out: dict[str, list[str]] = {}
    for d in sorted((run_dir / "02-scan" / student).glob("blocks-p*")):
        bdir = d / "blocks"
        if not bdir.is_dir():
            continue
        for img in sorted(bdir.glob("*.png")):
            key = "choice" if img.stem == "choice" else img.stem.lstrip("q")
            out.setdefault(key, []).append(img.relative_to(run_dir).as_posix())
    return out


def load_reads(run_dir: Path, student: str) -> dict[str, dict]:
    out = {}
    for p in sorted((run_dir / "02-scan" / student).glob("read-p*.json")):
        try:
            data = read_json(p)
        except Exception:  # noqa: BLE001
            continue
        for it in data.get("items") or []:
            out[str(it.get("id"))] = {"text": str(it.get("text") or ""),
                                      "empty": bool(it.get("empty")),
                                      "flags": list(it.get("flags") or []),
                                      "note": str(it.get("note") or "")}
    return out


def load_analysis(run_dir: Path, student: str) -> dict[str, dict]:
    p = run_dir / "04-analysis" / student / "analysis.xml"
    out = {}
    if not p.is_file():
        return out
    root = etree.parse(str(p)).getroot()
    for it in root.findall("items/item"):
        raw = (it.get("blank") or "").replace("、", ";").replace(",", ";")
        for b in [x.strip() for x in raw.split(";") if x.strip()]:
            out[b] = {"cause": it.get("cause") or "", "evidence": it.get("evidence") or ""}
    return out


def build_rows(run_dir: Path, students: list[str]) -> list[dict]:
    paper = load_paper(run_dir)
    scores = read_json(run_dir / "03-score" / "scores.json")
    rows: list[dict] = []
    for student in students:
        reads = load_reads(run_dir, student)
        analysis = load_analysis(run_dir, student)
        blocks = block_crops(run_dir, student)
        blanks = ((scores.get("students") or {}).get(student) or {}).get("blanks") or {}
        for bid, sc in blanks.items():
            info = paper.get(bid) or {}
            a = analysis.get(bid) or {}
            r = reads.get(bid) or {}
            qno = str(sc.get("question") or info.get("question") or "")
            qtype = info.get("type") or ""
            key = "choice" if qtype == "choice" else qno
            crops = list(blocks.get(key) or [])
            if not crops and a.get("evidence"):
                crops = [a["evidence"]]
            drawing = ("drawing" in (r.get("flags") or [])) or info.get("kind") == "drawing"
            rows.append({
                "student": student, "blank": bid, "question": qno, "type": qtype,
                "got": float(sc.get("got") or 0), "max": float(sc.get("max") or 0),
                "text": r.get("text") or "", "empty": bool(r.get("empty")),
                "answer": info.get("answer") or "",
                "topic": info.get("topic") or sc.get("topic") or "",
                "cause": a.get("cause") or "", "crops": crops,
                "drawing": drawing,
                "prompt": info.get("prompt") or "",
                "note": r.get("note") or "",
            })
    rows.sort(key=lambda x: (x["student"], int(x["question"] or 0), x["blank"]))
    return rows


def rel_to(page_dir: Path, target: Path) -> str:
    try:
        return os.path.relpath(target, page_dir).replace("\\", "/")
    except ValueError:
        return ""


def _field(key: str, view: str, control: str) -> str:
    return (f'<div class="f" data-fkey="{escape_html(key)}">'
            '<div class="f-hint">按 Esc 返回预览</div>'
            f'<div class="f-view">{view}</div>{control}</div>')


def render_row(r: dict) -> str:
    e = escape_html
    wrong = r["got"] < r["max"]
    key_text = f"{r['student']}|{r['blank']}|text"
    key_note = f"{r['student']}|{r['blank']}|note"
    key_got = f"{r['student']}|{r['blank']}|got"
    if r.get("drawing"):
        cap = r.get("note") or "（未描述，点击补一句画了什么）"
        cell = (f'<div class="f" data-fkey="{e(key_note)}">'
                '<div class="f-hint">按 Esc 返回预览</div>'
                f'<div class="f-row"><span class="drawtag">作图</span>'
                f'<div class="f-view">{e(cap)}</div></div>'
                f'<textarea class="ed" data-k="{e(key_note)}" '
                f'data-student="{e(r["student"])}" data-blank="{e(r["blank"])}" '
                f'data-field="note" data-old="{e(r.get("note") or "")}" '
                f'rows="2"></textarea></div>')
    else:
        cell = _field(key_text, rich(r["text"]),
                      f'<textarea class="ed" data-k="{e(key_text)}" '
                      f'data-student="{e(r["student"])}" data-blank="{e(r["blank"])}" '
                      f'data-field="text" data-old="{e(r["text"])}" rows="2"></textarea>')
    return (
        f'<tr class="row{" wrong" if wrong else ""}" data-wrong="{1 if wrong else 0}" '
        f'data-student="{e(r["student"])}" data-blank="{e(r["blank"])}">'
        f'<td class="no">{e(r["blank"])}</td>'
        f'<td>' + cell + '</td>'
        f'<td class="ref ro">' + rich(r["answer"]) + '</td>'
        f'<td class="pts ro">{r["got"]:g} / {r["max"]:g}</td>'
        f'<td class="ro">' + (rich(r["cause"]) if wrong else '<span class="muted">—</span>') + '</td>'
        '</tr>')


def pick_crops(rows: list[dict]) -> list[str]:
    for r in rows:
        if r.get("crops"):
            return r["crops"]
    return []


def shot_row(rows: list[dict], page_dir: Path, run_dir: Path) -> str:
    """每块自己的答题卡，吸顶在学生名下面；跨页并排显示。"""
    crops = pick_crops(rows)
    if not crops:
        return ""
    imgs = "".join(
        f'<img class="crop" src="{rel_to(page_dir, (run_dir / c).resolve())}" '
        f'alt="答题卡截图">' for c in crops)
    return f'<div class="shotbar"><div class="shotimgs">{imgs}</div></div>'


COLS = ('<colgroup><col style="width:9%"><col style="width:29%">'
        '<col style="width:25%"><col style="width:10%"><col style="width:27%">'
        '</colgroup>')


def render_qblock(qno: str, rows: list[dict], topics: dict[str, dict], page_dir: Path,
                  run_dir: Path, block_id: str) -> str:
    e = escape_html
    topics_of = sorted({r["topic"] for r in rows if r["topic"]})
    labels = [f"{t} {topics[t]['name']}" if t in topics else t for t in topics_of]
    lost = sum(r["max"] - r["got"] for r in rows)
    total = sum(r["max"] for r in rows)

    head = [f'<h3>第 {e(qno)} 题']
    head += [f'<span class="tag">{e(x)}</span>' for x in labels]
    head.append(f'<span class="tag">失 {lost:g}/{total:g}</span></h3>')

    table = ('<table>' + COLS + '<thead><tr><th>空</th><th>学生作答</th><th>参考答案</th>'
             '<th>得分</th><th>错因</th></tr></thead><tbody>'
             + "".join(render_row(r) for r in rows) + "</tbody></table>")
    cls = "qblock has-shot" if pick_crops(rows) else "qblock"
    return (f'<div class="{cls}" id="{escape_html(block_id)}">' + "".join(head)
            + shot_row(rows, page_dir, run_dir) + table + "</div>")


def render_choice(run_dir: Path, page_dir: Path, rows: list[dict], block_id: str) -> str:
    """选择题每空只有一分、一空一行，合并成一张表，整块共用一张答题卡。"""
    e = escape_html
    lost = sum(r["max"] - r["got"] for r in rows)
    total = sum(r["max"] for r in rows)
    table = ('<table>' + ('<colgroup><col style="width:9%"><col style="width:29%">'
                          '<col style="width:25%"><col style="width:10%">'
                          '<col style="width:27%"></colgroup>') +
             '<thead><tr><th>题</th><th>学生作答</th><th>参考答案</th>'
             '<th>得分</th><th>错因</th></tr></thead><tbody>'
             + "".join(render_row(r) for r in rows) + "</tbody></table>")
    cls = "qblock has-shot" if pick_crops(rows) else "qblock"
    return (f'<div class="{cls}" id="{e(block_id)}"><h3>选择题'
            f'<span class="tag">失 {lost:g}/{total:g}</span>'
            f'<span class="tag">{len(rows)} 题</span></h3>'
            + shot_row(rows, page_dir, run_dir) + table + "</div>")


def toc_link(bid: str, name: str, rows: list[dict]) -> str:
    """目录条目带丢分：全对绿、部分失分橙、全错红。"""
    lost = sum(r["max"] - r["got"] for r in rows)
    total = sum(r["max"] for r in rows)
    cls = "lv-ok" if lost <= 0 else ("lv-full" if lost >= total else "lv-part")
    return (f'<a class="toci {cls}" href="#{escape_html(bid)}" '
            f'data-target="{escape_html(bid)}">'
            f'<span class="tname">{escape_html(name)}</span>'
            f'<span class="tocscore">失 {lost:g}/{total:g}</span></a>')


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", "--run", dest="batch")
    ap.add_argument("--students", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--title", default="")
    ap.add_argument("--skip", default="",
                    help="本次不做教师校对：写跳过记录与原因（报告里不留审阅环节时用）")
    ap.add_argument("--skip-consent", default="",
                    help="用户同意跳过的原话；没有它 verify_pack 的审阅闸门不放行")
    args = ap.parse_args()

    run_dir = find_batch_dir(args.batch)
    if args.skip:
        # 跳过校对必须有记录：报告生成前没有审阅页与补丁时，verify_pack 会查这份记录。
        # 记录里必须带用户原话——agent 自己写的 reason 不算数，闸门只认 user_consent。
        if not args.skip_consent.strip():
            print("[未记录] 跳过错校要有用户本人的话：加 --skip-consent \"<用户原话>\"。\n"
                  "  「确认开始分析」只是确认输入清单，不等于同意不校对。", file=sys.stderr)
            return 2
        d = run_dir / "_ui" / "review"
        d.mkdir(parents=True, exist_ok=True)
        payload = {"skipped": True, "reason": args.skip.strip(),
                   "user_consent": {"text": args.skip_consent.strip(),
                                    "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")},
                   "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        (d / "skip.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
        print(f"[跳过校对] {args.skip.strip()}（用户原话：{args.skip_consent.strip()}）"
              f" → {d / 'skip.json'}")
        return 0
    if not (run_dir / "03-score" / "scores.json").is_file():
        print(f"[失败] 还没有判分汇总：先跑 score.py --batch {run_dir}"
              f"（审阅页要有得分才能按失分筛）", file=sys.stderr)
        return 2
    # 学生名单：默认看归因目录；归因还没做时（出报告前的批次审阅）看识别目录
    all_students = []
    ana_root = run_dir / "04-analysis"
    if ana_root.is_dir():
        all_students = sorted(p.name for p in ana_root.iterdir()
                              if p.is_dir() and (p / "analysis.xml").is_file())
    if not all_students:
        scan_root = run_dir / "02-scan"
        if scan_root.is_dir():
            all_students = sorted(p.name for p in scan_root.iterdir()
                                  if p.is_dir() and any(p.glob("read-p*.json")))
    if not all_students:
        print(f"[失败] 没有学生：{run_dir}", file=sys.stderr)
        return 2
    students = [s.strip() for s in args.students.split(",") if s.strip()] or all_students
    unknown = [s for s in students if s not in all_students]
    if unknown:
        print(f"[失败] 不认识的学生：{', '.join(unknown)}", file=sys.stderr)
        return 2

    out = Path(args.out) if args.out else run_dir / "_ui" / "review" / "batch-review.html"
    out.parent.mkdir(parents=True, exist_ok=True)

    rows = build_rows(run_dir, students)
    topics = load_topics()
    hist = rs.load_history(run_dir)

    sections = []
    toc = []
    for student in students:
        own = [r for r in rows if r["student"] == student]
        lost = sum(r["max"] - r["got"] for r in own)
        sections.append(
            f'<h2 class="stuhead">{escape_html(student)}'
            f'<span class="sub">失分 {lost:g} · {len(own)} 个空</span></h2>')
        by_q: dict[str, list[dict]] = {}
        choice = []
        for r in own:
            if r["type"] == "choice":
                choice.append(r)
            else:
                by_q.setdefault(r["question"], []).append(r)
        links = []
        if choice:
            bid = f"r-{student}-choice"
            sections.append(render_choice(run_dir, out.parent, choice, bid))
            links.append(toc_link(bid, "选择题", choice))
        for qno in sorted(by_q, key=lambda x: int(x or 0)):
            bid = f"r-{student}-{qno}"
            sections.append(render_qblock(qno, by_q[qno], topics, out.parent, run_dir, bid))
            links.append(toc_link(bid, f"第 {qno} 题", by_q[qno]))
        toc.append(f'<div class="tocgroup"><div class="toch">{escape_html(student)}</div>'
                   + "".join(links) + "</div>")

    session = time.strftime("r-%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    cfg = {"session": session, "fp": rs.run_fingerprint(run_dir), "run": run_dir.name,
           "round": len(hist.get("sessions") or []) + 1, "students": students}
    title = args.title or f'报告审阅 · {run_dir.name}'

    nav = ('<nav class="activity">'
           '<button class="act on" data-panel="toc" title="目录">'
           '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
           'stroke-width="1.8"><path d="M4 6h16M4 12h16M4 18h10"/></svg></button>'
           '<button class="act" data-panel="pending" title="待提交">'
           '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
           'stroke-width="1.8"><path d="M9 4h6M7 6h10v14H7z"/>'
           '<path d="M9 10h6M9 14h6M9 18h3"/></svg>'
           '<span class="badge" id="diffbadge" hidden>0</span></button></nav>')

    html = (
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
        f'<title>{escape_html(title)}</title><style>{CSS}</style></head><body>'
        f'<header><h1>{escape_html(title)}</h1><div class="meta">'
        f'<span class="chip">{escape_html(now_iso()[:19].replace("T", " "))}</span>'
        f'<span class="chip">指纹 {escape_html(cfg["fp"])}</span>'
        f'<span class="chip">第 {cfg["round"]} 轮</span>'
        f'<span class="chip">{len(students)} 名学生</span>'
        f'<span class="chip">会话 {escape_html(session)}</span>'
        '<span class="chip" id="curstudent">定位：—</span>'
        '<span class="chip" style="color:#a33">含学生数据，请勿外传</span>'
        '</div><div id="lockbar"></div></header>'
        '<div id="curtain"></div>'
        '<div class="app">' + nav +
        f'<aside class="side" id="panel-toc">{"".join(toc)}</aside>'
        '<aside class="side" id="panel-pending" hidden>'
        '<h3>待提交</h3>'
        '<div id="pcount" class="tip">0 处待导出</div>'
        '<ul id="pending"></ul>'
        '<button id="export" disabled>导出 .reviewpatch</button>'
        '<div class="tip">导出后这一页锁定，不能再改；agent 落盘后会重新生成一页。'
        '先改分再改错因没关系，导出时一起提交。</div></aside>'
        '<main>'
        '<div style="margin:8px 0 4px;font-size:12px;color:#66707d">'
        '<label><input type="checkbox" id="only-wrong"> 只看失分</label>'
        ' <span id="shown" style="margin-left:10px"></span>'
        ' <span style="margin-left:14px;color:#8a94a0">'
        '只改学生作答（含作图描述）；得分与错因由 agent 落盘后重新判分、重写归因</span>'
        ' <span style="margin-left:14px;color:#a33">■ 红底为失分空</span></div>'
        + "".join(sections) +
        '</main></div><div id="lb"><img alt=""></div>'
        f'<script>window.__REVIEW__={json.dumps(cfg, ensure_ascii=False)};</script>'
        f'<script>{JS}</script></body></html>')

    out.write_text(html, encoding="utf-8")
    print(f"[完成] {len(students)} 名学生，{len(rows)} 个空，{out}")
    print(f"       页面 {len(html.encode('utf-8')) / 1024:.0f} KB")
    print(f"       指纹 {cfg['fp']}，会话 {session}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
