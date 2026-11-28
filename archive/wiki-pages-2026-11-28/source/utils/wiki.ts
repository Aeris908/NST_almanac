function escapeHtml(value: string) {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
}

function renderPhoto(body: string, photos: Record<string, string>) {
  const parts = body.split("|")
  const id = parts[0].match(/photo(-?\d+_\d+)/i)?.[1] || ""
  const options = parts[1] || ""
  const caption = parts.slice(2).join("|").trim()
  const fromApi = photos[id] || ""
  const fromCaption = /^https?:\/\//i.test(caption) ? caption : ""
  const imageUrl = fromApi || fromCaption
  if (!imageUrl) return ""
  const size = options.match(/(\d+)x(\d+)px/i)
  const border = /noborder/i.test(options) ? "border:0;" : ""
  const dimensions = size
    ? ` width="${size[1]}" height="${size[2]}" style="width:${size[1]}px;height:${size[2]}px;${border}"`
    : (border ? ` style="${border}"` : "")
  const src = imageUrl.replace(/&/g, "&amp;").replace(/"/g, "%22")
  return `<img alt="" src="${src}"${dimensions}>`
}

function renderVideo(body: string, videos: Record<string, string>) {
  const parts = body.split("|")
  const id = parts[0].match(/video(-?\d+_\d+)/i)?.[1] || ""
  const options = parts[1] || ""
  const src = videos[id] || ""
  if (!id || !src || !/player/i.test(options)) return ""
  const size = options.match(/(\d+)x(\d+)px/i)
  const width = size?.[1] || "550"
  const height = size?.[2] || "309"
  const safe = src.replace(/&/g, "&amp;").replace(/"/g, "%22")
  return `<iframe class="wiki-video" title="Видео" src="${safe}" width="${width}" height="${height}" style="width:${width}px;height:${height}px" allow="autoplay; encrypted-media; fullscreen; picture-in-picture" allowfullscreen></iframe>`
}

const wikiColors = new Set(
  "aliceblue,antiquewhite,aqua,aquamarine,azure,beige,bisque,black,blanchedalmond,blue,blueviolet,brown,burlywood,cadetblue,chartreuse,chocolate,coral,cornflowerblue,cornsilk,crimson,cyan,darkblue,darkcyan,darkgoldenrod,darkgray,darkgreen,darkgrey,darkkhaki,darkmagenta,darkolivegreen,darkorange,darkorchid,darkred,darksalmon,darkseagreen,darkslateblue,darkslategray,darkslategrey,darkturquoise,darkviolet,deeppink,deepskyblue,dimgray,dimgrey,dodgerblue,firebrick,floralwhite,forestgreen,fuchsia,gainsboro,ghostwhite,gold,goldenrod,gray,green,greenyellow,honeydew,hotpink,indianred,indigo,ivory,khaki,lavender,lavenderblush,lawngreen,lemonchiffon,lightblue,lightcoral,lightcyan,lightgoldenrodyellow,lightgray,lightgreen,lightgrey,lightpink,lightsalmon,lightseagreen,lightskyblue,lightslategray,lightslategrey,lightsteelblue,lightyellow,lime,limegreen,linen,magenta,maroon,mediumaquamarine,mediumblue,mediumorchid,mediumpurple,mediumseagreen,mediumslateblue,mediumspringgreen,mediumturquoise,mediumvioletred,midnightblue,mintcream,mistyrose,moccasin,navajowhite,navy,oldlace,olive,olivedrab,orange,orangered,orchid,palegoldenrod,palegreen,paleturquoise,palevioletred,papayawhip,peachpuff,peru,pink,plum,powderblue,purple,rebeccapurple,red,rosybrown,royalblue,saddlebrown,salmon,sandybrown,seagreen,seashell,sienna,silver,skyblue,slateblue,slategray,slategrey,snow,springgreen,steelblue,tan,teal,thistle,tomato,turquoise,violet,wheat,white,whitesmoke,yellow,yellowgreen".split(","),
)

function wikiColor(name: string) {
  const key = name.toLowerCase()
  if (key === "grey" || key === "gray") return "#8a8378"
  return wikiColors.has(key) ? key : ""
}

function isObjectLink(target: string) {
  return /^(?:photo|page|topic|video|audio|doc|club|event|wall|album|note)/i.test(target)
}

function renderTitleLink(target: string, label?: string) {
  const title = target.replace(/_/g, " ").replace(/\s+/g, " ").trim()
  const text = (label ?? title).replace(/_/g, " ").replace(/\s+/g, " ").trim() || title
  if (!title) return ""
  const href = `/articles?title=${encodeURIComponent(title)}`
  const attr = escapeHtml(title).replace(/"/g, "&quot;")
  return `<a href="${href}" data-title="${attr}">${escapeHtml(text)}</a>`
}

function renderInline(value: string, photos: Record<string, string>, videos: Record<string, string>) {
  const slots: string[] = []
  const slot = (html: string) => {
    if (!html) return ""
    slots.push(html)
    return `\u0000slot${slots.length - 1}\u0000`
  }
  let marked = value.replace(/\[\[(photo-?\d+_\d+\|[^\]]*)\]\]/gi, (_match, body) => {
    return slot(renderPhoto(body, photos))
  })
  marked = marked.replace(/\[\[(video-?\d+_\d+\|[^\]]*)\]\]/gi, (match, body) => {
    if (!/player/i.test(body)) return match
    return slot(renderVideo(body, videos))
  })
  marked = marked.replace(/\[\[([^\]|]+)\|([^\]]+)\]\]/g, (match, target, label) => {
    if (isObjectLink(target)) return match
    return slot(renderTitleLink(target, label))
  })
  marked = marked.replace(/\[\[([^\]]+)\]\]/g, (match, target) => {
    if (isObjectLink(target)) return match
    return slot(renderTitleLink(target))
  })
  let text = escapeHtml(marked)
  text = text.replace(/\u0000slot(\d+)\u0000/g, (_match, index) => slots[Number(index)])
  text = text.replace(/&lt;(center|left|right)&gt;/gi, (_match, tag) => `<div class="wk-${tag.toLowerCase()}">`)
  text = text.replace(/&lt;\/(center|left|right)&gt;/gi, "</div>")
  text = text.replace(/&lt;br\s*\/?&gt;/gi, "<br>")
  text = text.replace(/&lt;s&gt;/gi, "<s>")
  text = text.replace(/&lt;\/s&gt;/gi, "</s>")
  text = text.replace(/&lt;([a-z]+)&gt;/gi, (match, name) => {
    const color = wikiColor(name)
    return color ? `<span class="wk-color" style="color:${color}">` : match
  })
  text = text.replace(/&lt;\/([a-z]+)&gt;/gi, (match, name) => (wikiColor(name) ? "</span>" : match))
  text = text.replace(/'''([\s\S]+?)'''/g, "<strong>$1</strong>")
  text = text.replace(/''([\s\S]+?)''/g, "<em>$1</em>")
  text = text.replace(/\[\[page-?\d+_(\d+)\|([^\]]+)\]\]/g, (_match, id, label) => {
    const caption = label.split("|").pop()?.trim() || id
    return `<a href="/articles/${id}" data-article="${id}">${caption}</a>`
  })
  text = text.replace(/\[\[(topic-\d+_\d+)(?:\|([^\]]*))?\]\]/gi, (_match, id, label) => {
    const caption = (label || id).trim() || id
    return `<a href="https://vk.ru/${id}" target="_blank" rel="noopener noreferrer">${caption}</a>`
  })
  text = text.replace(/\[\[[^\]|]+\|([^\]]+)\]\]/g, (_match, label) => {
    const caption = label.split("|").pop()?.trim() || ""
    if (!caption || /\d+x\d+px|noborder|nolink/.test(caption)) return ""
    return caption
  })
  text = text.replace(/\[\[[^\]]+\]\]/g, "")
  text = text.replace(/\[(https?:\/\/[^\s\]|]+)\|([^\]]+)\]/g, (_match, href, label) => {
    return `<a href="${href}" target="_blank" rel="noopener noreferrer">${label}</a>`
  })
  text = text.replace(/\[(https?:\/\/[^\s\]]+)\]/g, (_match, href) => {
    return `<a href="${href}" target="_blank" rel="noopener noreferrer">${href}</a>`
  })
  return text
}

function cellsFromLine(line: string) {
  const trimmed = line.trim()
  if (!trimmed || trimmed === "|-" || trimmed.startsWith("{|") || trimmed === "|}" || trimmed.startsWith("|~")) return []
  if (!trimmed.startsWith("|") && !trimmed.startsWith("!")) return []
  const header = trimmed.startsWith("!")
  const body = trimmed.replace(/^[!|]+/, "")
  return body.split(/\|\||!!/).map((value) => ({ header, value: value.trim() }))
}

function renderTable(block: string, photos: Record<string, string>, videos: Record<string, string>) {
  const rows = []
  let cells = []
  let trailing = ""
  const flush = () => {
    if (!cells.length) return
    const html = cells
      .map((cell) => {
        const tag = cell.header ? "th" : "td"
        return `<${tag}>${renderInline(cell.value, photos, videos)}</${tag}>`
      })
      .join("")
    rows.push(`<tr>${html}</tr>`)
    cells = []
  }
  for (const line of block.split("\n")) {
    const trimmed = line.trim()
    if (!trimmed || trimmed.startsWith("|~") || trimmed.startsWith("{|")) continue
    if (trimmed.startsWith("|-")) {
      flush()
      continue
    }
    if (trimmed.startsWith("|}")) {
      flush()
      trailing = trimmed.slice(2).trim()
      break
    }
    if (trimmed.startsWith("|") || trimmed.startsWith("!")) {
      cells.push(...cellsFromLine(line))
      continue
    }
    if (cells.length) cells[cells.length - 1].value += "\n" + trimmed
  }
  flush()
  return { html: `<table>${rows.join("")}</table>`, trailing }
}

function renderList(items: { marks: string, text: string }[], photos: Record<string, string>, videos: Record<string, string>) {
  let index = 0
  const typeAt = (marks: string, depth: number) => (marks[depth - 1] === "#" ? "ol" : "ul")
  const renderAt = (depth: number): string => {
    if (index >= items.length || items[index].marks.length < depth) return ""
    const type = typeAt(items[index].marks, depth)
    let html = `<${type}>`
    while (index < items.length && items[index].marks.length >= depth && typeAt(items[index].marks, depth) === type) {
      const item = items[index]
      if (item.marks.length > depth) {
        html += `<li>${renderAt(depth + 1)}</li>`
        continue
      }
      index += 1
      let inner = renderInline(item.text, photos, videos)
      if (index < items.length && items[index].marks.length > depth) inner += renderAt(depth + 1)
      html += `<li>${inner}</li>`
    }
    html += `</${type}>`
    return html
  }
  let html = ""
  while (index < items.length) html += renderAt(1)
  return html
}

function renderProse(block: string, photos: Record<string, string>, videos: Record<string, string>) {
  const lines = block.replace(/\r\n/g, "\n").split("\n")
  const html = []
  let list: { marks: string, text: string }[] = []
  const flushList = () => {
    if (!list.length) return
    html.push(renderList(list, photos, videos))
    list = []
  }
  for (const line of lines) {
    const trimmed = line.trim()
    if (/^\u0000hider\d+\u0000$/.test(trimmed)) {
      flushList()
      html.push(trimmed)
      continue
    }
    const item = trimmed.match(/^([*#]+)(.*)$/)
    if (item) {
      list.push({ marks: item[1], text: item[2].trim() })
      continue
    }
    flushList()
    const heading = trimmed.match(/^(={1,6})(.+)\1$/)
    if (heading) {
      const level = Math.min(6, Math.max(2, heading[1].length))
      html.push(`<h${level}>${renderInline(heading[2].trim(), photos, videos)}</h${level}>`)
      continue
    }
    if (!trimmed) {
      html.push("")
      continue
    }
    html.push(`<p>${renderInline(line, photos, videos)}</p>`)
  }
  flushList()
  return html.join("\n")
}

function renderHider(inner: string, photos: Record<string, string>, videos: Record<string, string>) {
  const breakAt = inner.indexOf("\n")
  const title = (breakAt === -1 ? inner : inner.slice(0, breakAt)).trim()
  const body = breakAt === -1 ? "" : inner.slice(breakAt + 1).replace(/\s+$/, "")
  const summary = renderInline(title, photos, videos) || "Спойлер"
  const content = body ? renderWiki(body, photos, videos) : ""
  return `<details class="hider"><summary>${summary}</summary><div class="hider-body">${content}</div></details>`
}

function extractHiders(source: string, photos: Record<string, string>, videos: Record<string, string>) {
  const hiders: string[] = []
  let text = ""
  let cursor = 0
  const marker = /\{\{Hider\|/gi
  while (cursor < source.length) {
    marker.lastIndex = cursor
    const found = marker.exec(source)
    if (!found) {
      text += source.slice(cursor)
      break
    }
    text += source.slice(cursor, found.index)
    let depth = 1
    let index = found.index + found[0].length
    while (index < source.length && depth > 0) {
      if (source.startsWith("{{", index)) {
        depth += 1
        index += 2
        continue
      }
      if (source.startsWith("}}", index)) {
        depth -= 1
        index += 2
        continue
      }
      index += 1
    }
    const inner = source.slice(found.index + found[0].length, depth === 0 ? index - 2 : index)
    text += `\u0000hider${hiders.length}\u0000`
    hiders.push(renderHider(inner, photos, videos))
    cursor = index
  }
  return { text, hiders }
}

export function renderWiki(source: string, photos: Record<string, string> = {}, videos: Record<string, string> = {}) {
  if (!source) return ""
  const extracted = extractHiders(source, photos, videos)
  const lines = extracted.text.replace(/\r\n/g, "\n").split("\n")
  const html = []
  const prose = []
  const flushProse = () => {
    if (!prose.length) return
    html.push(renderProse(prose.join("\n"), photos, videos))
    prose.length = 0
  }

  let index = 0
  while (index < lines.length) {
    if (!lines[index].trim().startsWith("{|")) {
      prose.push(lines[index])
      index += 1
      continue
    }

    flushProse()
    index += 1
    const table = []
    while (index < lines.length) {
      const trimmed = lines[index].trim()
      if (!trimmed || trimmed.startsWith("{|")) break
      if (trimmed.startsWith("|}")) {
        const rest = trimmed.slice(2).trim()
        if (rest) lines[index] = rest
        else index += 1
        break
      }
      table.push(lines[index])
      index += 1
    }
    const rendered = renderTable(table.join("\n"), photos, videos)
    html.push(rendered.html)
    if (rendered.trailing) prose.push(rendered.trailing)
  }

  flushProse()
  return html.join("\n").replace(/\u0000hider(\d+)\u0000/g, (_match, index) => extracted.hiders[Number(index)] || "")
}
