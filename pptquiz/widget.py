# -*- coding: utf-8 -*-
"""Deterministic inline checklist widget with client-side language switching.

The host renders ``show_widget(widget_code)``; writing the JS by hand every
time is error-prone, so the server emits a complete, self-contained fragment.
Both locales are embedded and switching happens in the browser with no extra
MCP call.
"""
import json

from . import usage

TITLES = {
    "zh": {
        "fixed": "MCP 固定提供（不可改）",
        "flow": "执行顺序",
        "confirm": "按以上选择继续",
    },
    "en": {
        "fixed": "Provided by MCP (locked)",
        "flow": "Execution order",
        "confirm": "Continue with these choices",
    },
}

STYLE = (
    "<style>"
    ".sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}"
    ".q{font-family:var(--font-sans);font-size:13px;line-height:1.6;color:var(--foreground)}"
    ".q .row{border:0.5px solid var(--border);border-radius:var(--border-radius-md);padding:8px 12px;margin-bottom:8px}"
    ".q .lab{font-weight:500;cursor:pointer}"
    ".q .ch{margin:4px 0 0 20px;display:flex;align-items:center;gap:12px;flex-wrap:wrap}"
    ".q .ch label{display:inline-flex;align-items:center;gap:4px;color:var(--muted-foreground)}"
    ".q .det{color:var(--muted-foreground);margin:4px 0 0 20px}"
    ".q h3{font-size:13px;font-weight:500;margin:16px 0 8px}"
    ".q .flow{color:var(--muted-foreground);padding-left:20px}"
    ".q .lang{display:flex;align-items:center;gap:8px;margin-bottom:12px;flex-wrap:wrap}"
    ".q .lang .hint{color:var(--muted-foreground);margin-right:4px}"
    ".q .lang button.pick{border:0.5px solid var(--border);background:transparent;color:var(--foreground);border-radius:var(--border-radius-md);padding:4px 12px;cursor:pointer}"
    ".q .lang button.pick.on{border:1px solid var(--status-info);background:var(--status-info-surface);color:var(--status-info)}"
    ".q .rng{display:flex;align-items:center;gap:10px;margin:6px 0 0 20px}"
    ".q .rng input[type=range]{flex:1;max-width:320px;accent-color:var(--status-info)}"
    ".q .rng output{min-width:44px;font-weight:500;color:var(--status-info)}"
    ".q .rngdot{display:inline-block;width:9px;height:9px;border-radius:50%;border:1px solid var(--status-info);vertical-align:middle;margin-right:5px}"
    "</style>"
)

_SCRIPT = r"""
<script>
const L = __PAYLOAD__;
let lang = 'zh';
const st = {};
function esc(s){return String(s==null?'':s).replace(/[&<>\"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;'}[c];});}
function collect(){
  document.querySelectorAll('[data-item]').forEach(function(r){
    var id=r.getAttribute('data-item');
    var cb=document.getElementById('on_'+id);
    var rg=document.getElementById('range_'+id);
    st[id]={on:cb?cb.checked:true,
            choice:(r.querySelector('input[type=radio]:checked')||{}).value||'',
            value:(document.getElementById('val_'+id)||{}).value||'',
            range:rg?rg.value:null};
  });
}
function markLang(){
  var zh=document.getElementById('qlang_zh'),en=document.getElementById('qlang_en');
  zh.className='pick'+(lang==='zh'?' on':'');
  en.className='pick'+(lang==='en'?' on':'');
}
function render(){
  collect();
  markLang();
  var d=L[lang],h='';
  d.adj.forEach(function(it){
    var s=st[it.id]||{on:it.checked,choice:'',value:'',range:null};
    h+='<div class="row" data-item="'+esc(it.id)+'">';
    if(it.input_type==='range'){
      var r=it.range||{min:0,max:100,step:5,default:15};
      var val=(s.range==null?r.default:s.range);
      h+='<label class="lab"><span class="rngdot"></span> '+esc(it.label)+'</label>';
      h+='<div class="det">'+esc(it.effect)+(it.param?' &middot; '+esc(it.param):'')+'</div>';
      h+='<div class="rng"><input type="range" id="range_'+esc(it.id)+'" min="'+r.min+'" max="'+r.max+'" step="'+r.step+'" value="'+val+'">'
        +'<output id="out_'+esc(it.id)+'">'+val+(r.unit||'')+'</output></div>';
    }else{
      var dis=s.on?'':'disabled';
      h+='<label class="lab"><input type="checkbox" id="on_'+esc(it.id)+'" '+(s.on?'checked':'')+'> '+esc(it.label)+'</label>';
      h+='<div class="det">'+esc(it.effect)+(it.param?' &middot; '+esc(it.param):'')+'</div><div class="ch">';
      it.choices.forEach(function(c){
        var ck=(s.choice||(c.checked?c.id:''))===c.id;
        h+='<label><input type="radio" name="'+esc(it.id)+'" value="'+esc(c.id)+'" '+(ck?'checked':'')+' '+dis+'>'+esc(c.label)+(c.recommended?' *':'')+'</label>';
        if(c.input){h+='<input type="text" id="val_'+esc(it.id)+'" value="'+esc(s.value)+'" placeholder="..." '+dis+'>';}
      });
      h+='</div>';
    }
    h+='</div>';
  });
  h+='<h3>'+esc(d.fixedTitle)+'</h3>';
  d.fixed.forEach(function(f){h+='<div class="row"><label><input type="checkbox" disabled checked> '+esc(f.label)+'</label><div class="det">'+esc(f.detail)+'</div></div>';});
  h+='<h3>'+esc(d.flowTitle)+'</h3><ol class="flow">'+d.flow.map(function(x){return '<li>'+esc(x)+'</li>';}).join('')+'</ol>';
  h+='<button id="qconfirm" type="button">'+esc(d.confirm)+' &#8599;</button>';
  document.getElementById('qroot').innerHTML=h;
  document.getElementById('qsum').textContent=d.how;
  document.querySelectorAll('[data-item] input[type=checkbox]').forEach(function(el){
    el.addEventListener('change',function(){
      var row=el.closest('[data-item]');
      row.querySelectorAll('input[type=radio],input[type=text]').forEach(function(x){x.disabled=!el.checked;});
    });
  });
  document.querySelectorAll('input[type=range]').forEach(function(el){
    el.addEventListener('input',function(){
      var id=el.id.replace(/^range_/,'');
      var unit=(L[lang].adj.filter(function(x){return x.id===id;})[0]||{}).range||{};
      var out=document.getElementById('out_'+id);
      if(out)out.textContent=el.value+(unit.unit||'');
    });
  });
  document.getElementById('qconfirm').addEventListener('click',function(){
    collect();
    var lines=[];
    Object.keys(st).forEach(function(id){
      var s=st[id];
      if(s.range!=null){lines.push(id+'='+s.range+'%');return;}
      if(s.on)lines.push(id+'='+(s.value||s.choice||'default'));
    });
    var msg=(lang==='en'?'Use these checklist choices (language=en, pass language="en" to start_generation; write analysis/stories/quiz in English): ':'按以下勾选要求继续（language=zh）：')+(lines.join(', ')||'all defaults');
    if(typeof sendPrompt==='function')sendPrompt(msg);
  });
}
document.getElementById('qlang_en').addEventListener('click',function(){lang='en';render();});
document.getElementById('qlang_zh').addEventListener('click',function(){lang='zh';render();});
render();
</script>
"""


def _slim(g, lang):
    """Keep only fields the widget renders, to keep the payload small."""
    adj = []
    for item in g["checklist"]["adjustable"]:
        adj.append({
            "id": item["id"],
            "label": item["label"],
            "checked": bool(item.get("checked")),
            "param": item.get("param", ""),
            "effect": item.get("effect", ""),
            "input_type": item.get("input_type", ""),
            "range": item.get("range", {}),
            "choices": [
                {
                    "id": c["id"],
                    "label": c["label"],
                    "checked": bool(c.get("checked")),
                    "recommended": bool(c.get("recommended")),
                    "input": bool(c.get("input")),
                }
                for c in item.get("choices", [])
            ],
        })
    fixed = [
        {"id": f["id"], "label": f["label"], "detail": f.get("detail", "")}
        for f in g["checklist"]["fixed"]
    ]
    return {
        "adj": adj,
        "fixed": fixed,
        "flow": g["recommended_flow"],
        "how": g["how_to_use"],
        "fixedTitle": TITLES[lang]["fixed"],
        "flowTitle": TITLES[lang]["flow"],
        "confirm": TITLES[lang]["confirm"],
    }


def checklist_html(scope=None) -> str:
    """Complete show_widget fragment with embedded zh/en locales."""
    bundle = usage.guide_bundle(scope=scope)
    payload = {
        lang: _slim(bundle["locales"][lang], lang) for lang in ("zh", "en")
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    raw = raw.replace("<", "\\u003c")
    script = _SCRIPT.replace("__PAYLOAD__", raw)
    return (
        '<h2 class="sr-only" id="qsum"></h2>'
        + STYLE
        + '<div class="q">'
        + '<div class="lang"><span class="hint" id="qlanghint">语言 / Language</span>'
        + '<button class="pick on" type="button" id="qlang_zh">中文</button>'
        + '<button class="pick" type="button" id="qlang_en">English</button></div>'
        + '<div id="qroot"></div></div>'
        + script
    )
