from html import escape
from urllib.parse import quote


def station_url(line, stage):
    return f"/station/{quote(line, safe='')}/{quote(stage, safe='')}"


def page(title, body):
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(title)} · 车间</title>
  <link rel="stylesheet" href="/style.css">
</head>
<body>
  <a class="skip" href="#main">跳到正文</a>
  <header class="masthead"><div class="shell topline">
    <a class="brand" href="/"><span class="brand-mark" aria-hidden="true"></span>车间</a>
    <span class="local">本机工作区</span>
  </div></header>
  <main class="shell" id="main">{body}</main>
</body>
</html>"""


def floor_band(icon, title, caption):
    return f"""<section class="floor-band">
      <span class="icon {icon}" aria-hidden="true"></span>
      <div class="band-label"><h2>{title}</h2><p>{caption}</p></div>
      <span class="reserved">预留</span>
    </section>"""


def home(lines, stages, stations):
    column_heads = "".join(f'<th scope="col">{escape(name)}</th>' for name in stages.values())
    rows = []
    for line, line_name in lines.items():
        cells = []
        for stage, stage_name in stages.items():
            people, metric, files = stations[line, stage]
            status = "已配置" if people or metric else "空位"
            if files:
                status = f"{len(files)} 份 SOP"
            label = escape(f"{line_name} · {stage_name}")
            cells.append(f"""<td><a class="station" href="{station_url(line, stage)}" aria-label="{label}">
              <span>{status}</span><span class="arrow" aria-hidden="true">↗</span>
            </a></td>""")
        rows.append(f'<tr><th scope="row"><span class="line-name">{escape(line_name)}</span></th>{"".join(cells)}</tr>')

    return page("车间图", f"""
      <div class="intro">
        <div><h1>车间图</h1><p>点开工位，查看 SOP、人、AI 帮手和一个数。</p></div>
        <div class="counts" aria-label="车间规模">
          <span><strong>{len(lines)}</strong> 条生意线</span>
          <span>每条 <strong>{len(stages)}</strong> 个工位</span>
        </div>
      </div>
      <section class="roof"><span class="icon bars" aria-hidden="true"></span>
        <h2>目标和看板</h2><span class="reserved">预留</span>
      </section>
      <div class="map-wrap" role="region" aria-label="生意线与工位" tabindex="0">
        <table class="map">
          <caption class="sr-only">选择生意线与工位的交点</caption>
          <thead><tr><th class="axis" scope="col">生意线</th>{column_heads}</tr></thead>
          <tbody>{"".join(rows)}</tbody>
        </table>
      </div>
      <div class="foundation">
        {floor_band("cycle", "一个圈", "每天派工 · 每周预测 · 每月对账")}
        {floor_band("book", "一本账", "每张工单经过的每一站")}
      </div>""")


def slot(icon, name, value):
    return f"""<section class="slot"><div class="slot-title">
      <span class="icon {icon}" aria-hidden="true"></span><h2>{name}</h2>
      </div><p class="slot-value">{value}</p></section>"""


def detail(line, stage, line_name, stage_name, people, metric, files):
    url = station_url(line, stage)
    title = f"{line_name} · {stage_name}"
    entries = []
    for file in files:
        link = f"{url}/sop/{quote(file.name, safe='')}"
        entries.append(f'<li><a href="{link}">{escape(file.name)} <span aria-hidden="true">↗</span></a></li>')
    listing = '<ul class="files">' + "".join(entries) + "</ul>" if entries else '<p class="empty">还没有 SOP 文件</p>'
    people_text = "、".join(escape(name) for name in people) or "待安排"
    metric_text = "待设置"
    if metric:
        metric_text = escape(metric["名称"])
        if metric.get("值") is not None:
            value = escape(str(metric["值"])) + escape(metric.get("单位", ""))
            metric_text += f' <strong class="metric">{value}</strong>'

    return page(title, f"""
      <nav class="back"><a href="/">← 返回车间图</a></nav>
      <div class="detail-intro"><p class="eyebrow">{escape(line_name)}生意线</p><h1>{escape(stage_name)}</h1></div>
      <section class="sop-panel">
        <div class="sop-title"><span class="icon sheet" aria-hidden="true"></span><h2>SOP</h2>
          <span class="file-count">{len(files)} 份文件</span></div>
        {listing}
        <p class="folder-hint">文件放在 <code>SOP/{escape(line)}/{escape(stage)}/</code>，刷新可见。</p>
      </section>
      <div class="slots">{slot("person", "人", people_text)}{slot("helper", "AI 帮手", "空位")}{slot("number", "一个数", metric_text)}</div>""")


def reader(line, stage, line_name, stage_name, name, text):
    label = escape(f"{line_name} · {stage_name}")
    return page(name, f"""
      <nav class="back"><a href="{station_url(line, stage)}">← 返回{label}</a></nav>
      <article class="reader"><h1>{escape(name)}</h1>
      <div class="sop-text">{escape(text)}</div></article>""")


def notice(title, message):
    return page(title, f'<div class="intro"><div><h1>{escape(title)}</h1><p>{escape(message)}</p></div></div><a class="back-link" href="/">返回车间图</a>')
