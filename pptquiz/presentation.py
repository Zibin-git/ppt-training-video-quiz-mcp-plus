# -*- coding: utf-8 -*-
"""Build a self-contained presentation HTML from story videos plus a quiz.

Output: <task_dir>/presentation.html plus story_01.mp4 ... in the same folder.
Page order: cover -> story pages -> quiz pages (one per question) -> score page
-> ending. Grading runs purely in the browser, so the ZIP stays fully offline.
"""
import html
from pathlib import Path


def esc(value):
    return html.escape(str(value or ""), quote=True)


def nl2br(value):
    return esc(value).replace("\n", "<br>")


UI_ZH = {
    "html_lang": "zh-CN", "doc_title": "培训视频与考核", "default_title": "PPT 视频演讲",
    "hint_video": "点击播放本故事；播完可自动翻到下一页（右上角开关）",
    "story_kicker": "故事", "story_default": "故事", "navhint": "← → / 空格 翻页 &nbsp;·&nbsp; F 全屏 &nbsp;·&nbsp; 点击左右边缘翻页",
    "single": "单选题", "multiple": "多选题", "quiz_kicker": "考核题",
    "submit": "提交本题", "next": "下一题 →", "quiz_nav": "选择答案后点「提交本题」即时判分；",
    "multi_hint": "多选题需选出全部正确答案才计分。", "single_hint": "单选题只计一个答案。",
    "score_kicker": "ASSESSMENT RESULT", "score_title": "考核成绩", "score_line": "得分",
    "accuracy": "正确率", "retry": "重新答题", "back_cover": "回到封面",
    "metric_story": "个故事", "metric_point": "个关键点", "metric_slide": "页原始PPT",
    "key_points": "关键点", "point_label": "要点", "start": "开始演讲 →", "metric_quiz": "道考核题",
    "end_title": "演讲完成", "end_line": "共 %d 个故事视频，已按 PPT 逻辑顺序串联。",
    "end_quiz": "已完成 %d 题考核。", "name_cover": "封面", "name_story": "故事",
    "name_quiz": "考核题", "name_score": "成绩", "name_end": "结束",
    "fb_ok": "✅ 回答正确！", "fb_bad": "❌ 回答错误。", "fb_answer": "正确答案：",
    "fb_expl": "解析：", "unanswered": "未作答", "mark_ok": "✔ 正确", "mark_bad": "✘ 错误",
    "your_answer": "你的答案：",
}
UI_EN = {
    "html_lang": "en", "doc_title": "Training video & assessment", "default_title": "PPT presentation",
    "hint_video": "Click to play this story; when it ends it can auto-advance (toggle at top right)",
    "story_kicker": "Story", "story_default": "Story", "navhint": "← → / Space to navigate &nbsp;·&nbsp; F for fullscreen &nbsp;·&nbsp; click page edges to navigate",
    "single": "Single choice", "multiple": "Multiple choice", "quiz_kicker": "Question",
    "submit": "Submit answer", "next": "Next question →", "quiz_nav": "Choose an answer and click submit to grade instantly;",
    "multi_hint": "Select all correct answers to score.", "single_hint": "Only one correct answer.",
    "score_kicker": "ASSESSMENT RESULT", "score_title": "Assessment result", "score_line": "Score",
    "accuracy": "Accuracy", "retry": "Try again", "back_cover": "Back to cover",
    "metric_story": "stories", "metric_point": "key points", "metric_slide": "source slides",
    "key_points": "Key points", "point_label": "Key point", "start": "Start presentation →", "metric_quiz": "quiz questions",
    "end_title": "Presentation complete", "end_line": "%d story videos, arranged in the PPT's logical order.",
    "end_quiz": "Completed %d quiz questions.", "name_cover": "Cover", "name_story": "Story",
    "name_quiz": "Question", "name_score": "Score", "name_end": "End",
    "fb_ok": "Correct!", "fb_bad": "Incorrect.", "fb_answer": "Correct answer: ",
    "fb_expl": "Explanation: ", "unanswered": "No answer", "mark_ok": "✔ Correct", "mark_bad": "✘ Wrong",
    "your_answer": "Your answer: ",
}


def ui_strings(language="zh"):
    return UI_EN if str(language or "").lower().startswith("en") else UI_ZH


def build_presentation(meta, stories, task_dir):
    """Write presentation.html into task_dir and return its path."""
    task_dir = Path(task_dir)
    ui = ui_strings(meta.get("language"))
    title = meta.get("title") or ui["default_title"]
    analysis = meta.get("analysis") if isinstance(meta.get("analysis"), dict) else {}
    logic = analysis.get("logic", "")
    key_points = analysis.get("key_points") or []

    quiz_result = meta.get("quiz_result") if isinstance(meta.get("quiz_result"), dict) else {}
    questions = [q for q in (quiz_result.get("questions") or []) if isinstance(q, dict)]
    quiz_on = bool(questions) and bool((meta.get("quiz") or {}).get("enabled", True))

    cover_points = "".join(
        "<li><span class='num'>%02d</span>%s</li>" % (i + 1, esc(p.get("text", "")))
        for i, p in enumerate(key_points[:12])
    )
    pages = []
    for i, s in enumerate(stories, 1):
        keywords = "".join(
            "<span class='kw'>%s</span>" % esc(k) for k in (s.get("keywords") or [])[:8]
        )
        pages.append("""
<section class="page story" data-index="{idx}" data-video="{video}">
  <div class="sheet">
    <div class="stage">
      <div class="stage-head"><span class="chapter">STORY {idx:02d} / {total:02d}</span>
        <span class="tag">{video}</span></div>
      <video class="clip" src="{video}" controls playsinline preload="metadata"></video>
      <p class="hint-video">{ui_hint_video}</p>
    </div>
    <aside class="notes">
      <div class="kicker">{ui_story_kicker} {idx:02d}</div>
      <h2>{title}</h2>
      <p class="synopsis">{synopsis}</p>
      <div class="kwbox">{keywords}</div>
      <div class="rule"></div>
      <p class="navhint">{ui_navhint}</p>
    </aside>
  </div>
</section>""".format(
            idx=i, total=len(stories),
            ui_hint_video=ui["hint_video"], ui_story_kicker=ui["story_kicker"],
            ui_navhint=ui["navhint"],
            video=esc(s.get("video_file", "story_%02d.mp4" % i)),
            title=esc(s.get("title", "%s %d" % (ui["story_default"], i))),
            synopsis=nl2br(s.get("synopsis", "")),
            keywords=keywords,
        ))

    # ---- quiz pages -------------------------------------------------------
    quiz_pages = []
    if quiz_on:
        total_q = len(questions)
        for i, q in enumerate(questions, 1):
            opts = q.get("options") or []
            single = q.get("type") != "multiple"
            input_type = "radio" if single else "checkbox"
            type_label = ui["single"] if single else ui["multiple"]
            opt_html = "".join(
                '<label class="opt"><input type="{it}" name="q{qi}" value="{k}">'
                '<span class="optkey">{k}</span><span class="opttext">{t}</span></label>'.format(
                    it=input_type, qi=i, k=esc(o.get("key", "")), t=esc(o.get("text", "")))
                for o in opts
            )
            answer = ",".join(str(a) for a in (q.get("answer") or []))
            quiz_pages.append("""
<section class="page quiz" data-index="{idx}" data-answer="{answer}" data-expl="{expl}">
  <div class="sheet quiz-sheet">
    <div class="qhead"><span class="kicker">{ui_quiz_kicker} {i:02d} / {total:02d}</span>
      <span class="tag">{type_label} · {ui_point_label} #{point}</span></div>
    <h2 class="qtitle">{question}</h2>
    <div class="options">{options}</div>
    <div class="qfeedback" style="display:none"></div>
    <div class="qactions">
      <button class="submit-q" data-q="{idx}">{ui_submit}</button>
      <button class="next-q" data-q="{idx}" style="display:none">{ui_next}</button>
    </div>
    <p class="navhint">{ui_quiz_nav} {multi_hint}</p>
  </div>
</section>""".format(
                idx=len(stories) + i, i=i, total=total_q,
                answer=esc(answer), expl=esc(q.get("explanation", "")),
                type_label=type_label, point=esc(q.get("point_id", 0)),
                question=nl2br(q.get("question", "")), options=opt_html,
                ui_quiz_kicker=ui["quiz_kicker"],
                ui_point_label=ui["point_label"],
                ui_submit=ui["submit"], ui_next=ui["next"], ui_quiz_nav=ui["quiz_nav"],
                multi_hint=ui["multi_hint"] if not single else ui["single_hint"],
            ))

    # ---- score page -------------------------------------------------------
    score_page = ""
    if quiz_on:
        score_page = """
<section class="page score" data-index="{idx}">
  <div class="sheet score-sheet">
    <div class="kicker">{ui_score_kicker}</div>
    <h1>{ui_score_title}</h1>
    <div class="scoreline">{ui_score_line} <span id="scoreNum">0</span> / {total} &nbsp;·&nbsp; {ui_accuracy} <span id="scoreRate">0%</span></div>
    <div class="review" id="review"></div>
    <div class="qactions">
      <button class="start" id="retryBtn">{ui_retry}</button>
      <button class="ghost" id="backCoverBtn">{ui_back_cover}</button>
    </div>
  </div>
</section>""".format(idx=len(stories) + len(questions) + 1, total=len(questions),
                     ui_score_kicker=ui["score_kicker"], ui_score_title=ui["score_title"],
                     ui_score_line=ui["score_line"], ui_accuracy=ui["accuracy"],
                     ui_retry=ui["retry"], ui_back_cover=ui["back_cover"])

    cover = """
<section class="page cover active" data-index="0">
  <div class="sheet cover-sheet">
    <div class="kicker">PPT · TRAINING VIDEO + ASSESSMENT</div>
    <h1>{title}</h1>
    <p class="logic">{logic}</p>
    <div class="cover-grid">
      <div><span class="metric">{nstory}</span><span class="metric-label">{ui_metric_story}</span></div>
      <div><span class="metric">{npoint}</span><span class="metric-label">{ui_metric_point}</span></div>
      <div><span class="metric">{nslide}</span><span class="metric-label">{ui_metric_slide}</span></div>
      {quiz_metric}
    </div>
    <div class="pointbox"><h3>{ui_key_points}</h3><ol>{points}</ol></div>
    <button class="start" id="startBtn">{ui_start}</button>
  </div>
</section>""".format(
        title=esc(title), logic=nl2br(logic),
        ui_metric_story=ui["metric_story"], ui_metric_point=ui["metric_point"],
        ui_metric_slide=ui["metric_slide"], ui_key_points=ui["key_points"],
        ui_start=ui["start"],
        nstory=len(stories), npoint=len(key_points),
        nslide=int(meta.get("slide_count") or 0), points=cover_points,
        quiz_metric=("<div><span class='metric'>%d</span><span class='metric-label'>%s</span></div>"
                     % (len(questions), ui["metric_quiz"])) if quiz_on else "",
    )

    ending = """
<section class="page ending" data-index="{end}">
  <div class="sheet end-sheet">
    <div class="kicker">THE END</div>
    <h1>{ui_end_title}</h1>
    <p>{end_line} {quiz_note}</p>
    <button class="start" id="restartBtn">{ui_back_cover}</button>
  </div>
</section>""".format(end=len(stories) + len(questions) + (2 if quiz_on else 1) + 1,
                     n=len(stories), ui_end_title=ui["end_title"],
                     ui_back_cover=ui["back_cover"],
                     end_line=ui["end_line"] % len(stories),
                     quiz_note=(ui["end_quiz"] % len(questions)) if quiz_on else "")

    all_pages = [cover] + pages + quiz_pages + ([score_page] if quiz_on else []) + [ending]
    page_count = len(all_pages)
    names = [ui["name_cover"]] + [s.get("title", ui["name_story"]) for s in stories] \
        + (["%s %d" % (ui["name_quiz"], i) for i in range(1, len(questions) + 1)] if quiz_on else []) \
        + ([ui["name_score"]] if quiz_on else []) + [ui["name_end"]]
    dots = "".join(
        "<button class='dot%s' data-go='%d' title='%s'></button>"
        % (" active" if i == 0 else "", i, esc(name))
        for i, name in enumerate(names)
    )

    doc = """<!DOCTYPE html>
<html lang="{ui_html_lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · {ui_doc_title}</title>
<style>
:root{{--bg:#0e1014;--sheet:#191c22;--sheet2:#20242c;--line:#343945;--text:#eef1f6;--muted:#a7b0be;--accent:#6ec7d9;--gold:#e0b978;--ok:#5fd0a6;--err:#f7768e}}
*{{box-sizing:border-box}}
html,body{{margin:0;height:100%;background:var(--bg);color:var(--text);font-family:system-ui,-apple-system,"Segoe UI","Microsoft YaHei","PingFang SC","Noto Sans CJK SC",sans-serif}}
body{{overflow:hidden}}
#top{{height:58px;display:flex;align-items:center;gap:14px;padding:0 22px;border-bottom:1px solid var(--line);background:#13161b}}
#brand{{font-weight:700;color:var(--accent);font-size:15px;max-width:38vw;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
#counter{{font-size:13px;color:var(--muted);margin-left:auto}}
button{{font-family:inherit;cursor:pointer}}
.tbtn{{background:transparent;border:1px solid var(--line);color:var(--text);border-radius:8px;padding:6px 13px;font-size:12px}}
.tbtn:hover{{border-color:var(--accent);color:var(--accent)}}
.tbtn.on{{border-color:var(--accent);color:var(--accent);background:#18323a}}
#deck{{position:absolute;inset:58px 0 46px;perspective:1800px;overflow:hidden}}
.page{{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;padding:22px 34px;
  opacity:0;pointer-events:none;transform:rotateY(88deg) scale(.96);transform-origin:left center;
  transition:transform .72s cubic-bezier(.22,.72,.2,1),opacity .48s ease;backface-visibility:hidden}}
.page.active{{opacity:1;pointer-events:auto;transform:rotateY(0) scale(1);z-index:5}}
.page.leave-left{{opacity:0;transform:rotateY(-88deg) scale(.96);transform-origin:right center;z-index:4}}
.page.leave-right{{opacity:0;transform:rotateY(88deg) scale(.96);transform-origin:left center;z-index:4}}
.sheet{{width:min(1340px,100%);height:min(720px,100%);background:linear-gradient(145deg,var(--sheet),var(--sheet2));
  border:1px solid var(--line);border-radius:18px;box-shadow:0 26px 70px rgba(0,0,0,.55);
  display:grid;grid-template-columns:minmax(0,1.6fr) minmax(280px,1fr);gap:26px;padding:26px;overflow:hidden}}
.stage{{min-width:0;display:flex;flex-direction:column;justify-content:center}}
.stage-head{{display:flex;justify-content:space-between;align-items:center;margin-bottom:12px}}
.chapter,.kicker{{color:var(--accent);font-size:11px;letter-spacing:.16em;font-weight:700}}
.tag{{font-size:11px;color:var(--muted);border:1px solid var(--line);border-radius:6px;padding:3px 8px}}
.clip{{width:100%;max-height:74vh;background:#000;border-radius:12px;display:block}}
.hint-video{{font-size:11px;color:var(--muted);margin:10px 0 0}}
.notes{{display:flex;flex-direction:column;justify-content:center;min-width:0}}
.notes h2{{font-size:clamp(20px,2.3vw,32px);line-height:1.25;margin:12px 0 18px}}
.synopsis{{font-size:15px;line-height:1.95;color:#d9dee8;margin:0 0 22px}}
.kwbox{{display:flex;flex-wrap:wrap;gap:8px}}
.kw{{font-size:11px;color:var(--gold);border:1px solid #6a5734;background:#2a2418;border-radius:999px;padding:5px 11px}}
.rule{{height:1px;background:linear-gradient(90deg,var(--accent),transparent);margin:26px 0 14px}}
.navhint{{font-size:11px;color:var(--muted);line-height:1.8}}
.cover-sheet,.end-sheet{{display:flex;flex-direction:column;justify-content:center;gap:14px;padding:48px 60px}}
.cover-sheet h1,.end-sheet h1{{font-size:clamp(30px,4.2vw,56px);margin:0;line-height:1.2}}
.logic{{color:var(--muted);font-size:15px;line-height:1.9;max-width:860px;margin:0}}
.cover-grid{{display:flex;gap:36px;margin:12px 0 4px;flex-wrap:wrap}}
.cover-grid div{{display:flex;flex-direction:column}}
.metric{{font-size:34px;font-weight:800;color:var(--accent)}}
.metric-label{{font-size:12px;color:var(--muted)}}
.pointbox{{background:#15181e;border:1px solid var(--line);border-radius:12px;padding:14px 20px;max-height:180px;overflow:auto}}
.pointbox h3{{font-size:12px;color:var(--gold);margin:0 0 8px;letter-spacing:.1em}}
.pointbox ol{{margin:0;padding-left:22px;color:#cdd4df;font-size:12px;line-height:1.9}}
.num{{color:var(--accent);font-weight:700;margin-right:8px}}
.start{{align-self:flex-start;background:var(--accent);color:#0a1b20;border:none;border-radius:9px;padding:11px 24px;font-size:14px;font-weight:700}}
.end-sheet p{{color:var(--muted)}}
/* quiz + score */
.quiz-sheet,.score-sheet{{display:flex;flex-direction:column;justify-content:center;gap:16px;padding:32px 46px;overflow:auto}}
.qhead{{display:flex;justify-content:space-between;align-items:center}}
.qtitle{{font-size:clamp(18px,2.2vw,28px);line-height:1.45;margin:0}}
.options{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}}
.opt{{display:flex;align-items:flex-start;gap:11px;border:1px solid var(--line);border-radius:11px;
  padding:13px 15px;background:#151920;cursor:pointer;transition:.16s;line-height:1.5}}
.opt:hover{{border-color:var(--accent)}}
.opt.correct{{border-color:var(--ok);background:#17332c}}
.opt.wrong{{border-color:var(--err);background:#38202a}}
.opt input{{margin-top:3px;accent-color:var(--accent);flex:none}}
.optkey{{font-weight:800;color:var(--accent);min-width:18px}}
.opttext{{font-size:14px;color:#dce2ec}}
.qfeedback{{border-radius:10px;padding:12px 16px;font-size:13px;line-height:1.7}}
.qfeedback.ok{{background:#17332c;border:1px solid #2f5d50;color:var(--ok)}}
.qfeedback.bad{{background:#38202a;border:1px solid #6b3540;color:#ffb3c0}}
.qactions{{display:flex;gap:12px;align-items:center}}
.submit-q,.next-q{{background:var(--accent);color:#0a1b20;border:none;border-radius:9px;padding:10px 22px;font-size:13px;font-weight:700}}
.next-q{{background:var(--gold);color:#1a1408}}
.ghost{{background:transparent;color:var(--text);border:1px solid var(--line);border-radius:9px;padding:10px 20px;font-size:13px}}
.scoreline{{font-size:17px;color:var(--muted)}}
.scoreline span{{font-size:30px;font-weight:800;color:var(--accent)}}
.review{{display:flex;flex-direction:column;gap:8px;max-height:48vh;overflow:auto;padding-right:6px}}
.ritem{{border:1px solid var(--line);border-radius:9px;padding:9px 13px;background:#151920;font-size:12px;line-height:1.65}}
.ritem .rhead{{display:flex;justify-content:space-between;gap:10px;margin-bottom:5px}}
.ritem .right{{color:var(--ok);font-weight:700}}
.ritem .wrong{{color:var(--err);font-weight:700}}
.ritem .ans{{color:var(--muted)}}
.ritem .expl{{color:#c4ccd8;margin-top:4px}}
#dots{{position:absolute;bottom:0;left:0;right:0;height:46px;display:flex;align-items:center;justify-content:center;gap:8px;background:#13161b;border-top:1px solid var(--line);overflow:auto}}
.dot{{width:9px;height:9px;border-radius:50%;border:1px solid var(--muted);background:transparent;padding:0;flex:none}}
.dot.active{{background:var(--accent);border-color:var(--accent);transform:scale(1.25)}}
.edge{{position:absolute;top:50%;transform:translateY(-50%);width:46px;height:90px;z-index:8;background:transparent;border:none;color:var(--muted);font-size:28px;opacity:.25}}
.edge:hover{{opacity:1;color:var(--accent)}}
#prevEdge{{left:4px}}#nextEdge{{right:4px}}
@media(max-width:900px){{.sheet{{grid-template-columns:1fr;overflow:auto}}.notes{{padding-bottom:12px}}.clip{{max-height:46vh}}
  .options{{grid-template-columns:1fr}}.cover-sheet,.end-sheet,.quiz-sheet,.score-sheet{{padding:24px}}}}
</style>
</head>
<body>
<div id="top">
  <span id="brand">{title}</span>
  <span id="counter">封面</span>
  <button class="tbtn on" id="autoBtn" title="视频播完后自动翻页">播完自动翻页：开</button>
  <button class="tbtn" id="fullBtn">全屏 F</button>
</div>
<div id="deck">
  <button class="edge" id="prevEdge" aria-label="上一页">‹</button>
  <button class="edge" id="nextEdge" aria-label="下一页">›</button>
  {cover}
  {pages}
  {quiz_pages}
  {score_page}
  {ending}
</div>
<div id="dots">{dots}</div>
<script>
(function(){{
  const pages=[...document.querySelectorAll('.page')];
  const dots=[...document.querySelectorAll('.dot')];
  const counter=document.getElementById('counter');
  const autoBtn=document.getElementById('autoBtn');
  const quizPages=pages.filter(p=>p.classList.contains('quiz'));
  const names={names};
  let cur=0,auto=true,busy=false;
  const answers={{}};
  function render(n,dir){{
    if(n<0||n>=pages.length||n===cur||busy)return;
    busy=true;
    const from=pages[cur],to=pages[n];
    from.classList.remove('active');
    from.classList.add(dir>0?'leave-left':'leave-right');
    const sv=from.querySelector('video'); if(sv)sv.pause();
    to.classList.remove('leave-left','leave-right');
    requestAnimationFrame(()=>requestAnimationFrame(()=>to.classList.add('active')));
    cur=n;
    from.querySelectorAll('video').forEach(v=>{{try{{v.currentTime=0}}catch(e){{}}}});
    update();
    if(to.classList.contains('score'))renderScore();
    setTimeout(()=>{{from.classList.remove('leave-left','leave-right');busy=false;
      const tv=to.querySelector('video');if(tv){{tv.currentTime=0;tv.play().catch(()=>{{}});}}
    }},740);
  }}
  function update(){{
    counter.textContent=cur===0?'封面':(cur===pages.length-1?'结束':(cur+' / '+(pages.length-2)));
    dots.forEach((d,i)=>d.classList.toggle('active',i===cur));
  }}
  function go(n){{render(n,n>cur?1:-1)}}
  function next(){{go(cur+1)}}function prev(){{go(cur-1)}}
  document.getElementById('startBtn').onclick=next;
  document.getElementById('restartBtn').onclick=()=>go(0);
  document.getElementById('nextEdge').onclick=next;
  document.getElementById('prevEdge').onclick=prev;
  dots.forEach(d=>d.onclick=()=>go(parseInt(d.dataset.go)));
  autoBtn.onclick=()=>{{auto=!auto;autoBtn.classList.toggle('on',auto);
    autoBtn.textContent='播完自动翻页：'+(auto?'开':'关');}};
  document.getElementById('fullBtn').onclick=()=>{{
    if(!document.fullscreenElement)document.documentElement.requestFullscreen();
    else document.exitFullscreen();}};
  document.addEventListener('keydown',e=>{{
    if(e.target&&/^(INPUT|TEXTAREA)$/.test(e.target.tagName))return;
    if(e.key==='ArrowRight'||e.key===' '||e.key==='PageDown'){{e.preventDefault();next();}}
    if(e.key==='ArrowLeft'||e.key==='PageUp'){{e.preventDefault();prev();}}
    if(e.key.toLowerCase()==='f'){{document.getElementById('fullBtn').click();}}
  }});
  pages.forEach(p=>{{
    const v=p.querySelector('video');
    if(v)v.addEventListener('ended',()=>{{if(auto&&p.classList.contains('story')&&cur===pages.indexOf(p))next();}});
  }});

  // ---- assessment --------------------------------------------------------
  function selectedOf(page){{
    return [...page.querySelectorAll('input:checked')].map(x=>x.value).sort();
  }}
  function sameSet(a,b){{
    if(a.length!==b.length)return false;
    for(let i=0;i<a.length;i++)if(a[i]!==b[i])return false;
    return true;
  }}
  function submitQuestion(btn){{
    const page=btn.closest('.page');
    const picked=selectedOf(page);
    if(!picked.length)return;
    const correct=(page.dataset.answer||'').split(',').filter(Boolean).sort();
    const ok=sameSet(picked,correct);
    page.querySelectorAll('.opt').forEach(o=>{{
      const key=o.querySelector('input').value;
      o.classList.remove('correct','wrong');
      if(correct.indexOf(key)>=0)o.classList.add('correct');
      else if(picked.indexOf(key)>=0)o.classList.add('wrong');
      o.querySelector('input').disabled=true;
    }});
    const fb=page.querySelector('.qfeedback');
    fb.style.display='block';
    fb.className='qfeedback '+(ok?'ok':'bad');
    fb.innerHTML=(ok?'{ui_fb_ok}':'{ui_fb_bad}')+' {ui_fb_answer}<b>'+correct.join('、')+'</b>'
      +(page.dataset.expl?'<br>{ui_fb_expl}'+page.dataset.expl:'');
    btn.style.display='none';
    page.querySelector('.next-q').style.display='inline-block';
    answers[page.dataset.index]={{ok:ok,picked:picked,correct:correct}};
  }}
  document.querySelectorAll('.submit-q').forEach(b=>b.onclick=()=>submitQuestion(b));
  document.querySelectorAll('.next-q').forEach(b=>b.onclick=()=>go(parseInt(b.dataset.q)+1));
  function renderScore(){{
    const scorePage=document.querySelector('.page.score');
    if(!scorePage)return;
    const total=quizPages.length;
    let score=0;
    const list=quizPages.map((p,i)=>{{
      const r=answers[p.dataset.index];
      const ok=!!(r&&r.ok);
      if(ok)score++;
      const picked=r?r.picked.join('、'):'{ui_unanswered}';
      const correct=(p.dataset.answer||'').split(',').filter(Boolean).join('、');
      const q=p.querySelector('.qtitle').textContent;
      return '<div class="ritem"><div class="rhead"><span>'+q+'</span><span class="'+(ok?'right':'wrong')+'">'+(ok?'{ui_mark_ok}':'{ui_mark_bad}')+'</span></div>'+
        '<div class="ans">{ui_your_answer}'+picked+'　|　{ui_fb_answer}'+correct+'</div>'+
        (p.dataset.expl?'<div class="expl">{ui_fb_expl}'+p.dataset.expl+'</div>':'')+'</div>';
    }}).join('');
    document.getElementById('scoreNum').textContent=score;
    document.getElementById('scoreRate').textContent=(total?Math.round(score/total*100):0)+'%';
    document.getElementById('review').innerHTML=list;
  }}
  const retry=document.getElementById('retryBtn');
  if(retry)retry.onclick=()=>{{
    quizPages.forEach(p=>{{
      p.querySelectorAll('input').forEach(x=>{{x.checked=false;x.disabled=false;}});
      p.querySelectorAll('.opt').forEach(o=>o.classList.remove('correct','wrong'));
      const fb=p.querySelector('.qfeedback');fb.style.display='none';fb.innerHTML='';
      p.querySelector('.submit-q').style.display='inline-block';
      p.querySelector('.next-q').style.display='none';
      delete answers[p.dataset.index];
    }});
    go(quizPages.length?pages.indexOf(quizPages[0]):0);
  }};
  const backCover=document.getElementById('backCoverBtn');
  if(backCover)backCover.onclick=()=>go(0);
  const first=pages[0].querySelector('video');if(first)first.play().catch(()=>{{}});
  update();
}})();
</script>
</body>
</html>""".format(
        title=esc(title), cover=cover, pages="\n".join(pages),
        quiz_pages="\n".join(quiz_pages), score_page=score_page, ending=ending,
        dots=dots, names="[" + ",".join('"%s"' % esc(n) for n in names) + "]",
        ui_html_lang=ui["html_lang"], ui_doc_title=ui["doc_title"],
        ui_fb_ok=ui["fb_ok"], ui_fb_bad=ui["fb_bad"],
        ui_fb_answer=ui["fb_answer"], ui_fb_expl=ui["fb_expl"],
        ui_unanswered=ui["unanswered"], ui_mark_ok=ui["mark_ok"],
        ui_mark_bad=ui["mark_bad"], ui_your_answer=ui["your_answer"],
    )
    out = task_dir / "presentation.html"
    out.write_text(doc, encoding="utf-8")
    return out
