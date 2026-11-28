import { Node, mergeAttributes } from "@tiptap/core";
import { Color } from "@tiptap/extension-color";
import Image from "@tiptap/extension-image";
import Subscript from "@tiptap/extension-subscript";
import Superscript from "@tiptap/extension-superscript";
import { TableKit } from "@tiptap/extension-table";
import TextAlign from "@tiptap/extension-text-align";
import { TextStyle } from "@tiptap/extension-text-style";
import StarterKit from "@tiptap/starter-kit";

import { safeContentUrl } from "./model.js";

const ALLOWED_CLASSES = new Set([
  "wiki-align-center", "wiki-align-left", "wiki-align-right", "wiki-color-gray",
  "wiki-video", "wiki-photo", "wiki-caption", "hider", "hider-body",
  "wiki-table-compact", "wiki-table-fixed",
]);

function allowedClasses(element) {
  return [...element.classList].filter((name) => ALLOWED_CLASSES.has(name)).join(" ");
}

function safeStyle(value) {
  const styles = [];
  for (const declaration of String(value || "").split(";")) {
    if (!declaration.includes(":")) continue;
    const [rawName, rawValue] = declaration.split(":", 2);
    const name = rawName.trim().toLowerCase();
    const normalized = rawValue.trim().toLowerCase();
    if (name === "text-align" && ["left", "right", "center", "justify"].includes(normalized)) {
      styles.push(`text-align: ${normalized}`);
    } else if (name === "color" && (/^#[0-9a-f]{3,8}$/.test(normalized) || /^[a-z]+$/.test(normalized))) {
      styles.push(`color: ${normalized}`);
    }
  }
  return styles.join("; ");
}

const WikiSpan = Node.create({
  name: "wikiSpan",
  group: "inline",
  inline: true,
  content: "inline*",
  addAttributes() {
    return {
      class: {
        default: null,
        parseHTML: (element) => allowedClasses(element) || null,
        renderHTML: (attributes) => attributes.class ? { class: attributes.class } : {},
      },
      style: {
        default: null,
        parseHTML: (element) => safeStyle(element.getAttribute("style")) || null,
        renderHTML: (attributes) => attributes.style ? { style: attributes.style } : {},
      },
    };
  },
  parseHTML: [{
    tag: "span",
    getAttrs: (element) => (allowedClasses(element) || safeStyle(element.getAttribute("style")) ? {} : false),
  }],
  renderHTML: ({ node, HTMLAttributes }) => [
    "span",
    mergeAttributes(HTMLAttributes, { class: node.attrs.class, style: node.attrs.style }),
    0,
  ],
});

const Summary = Node.create({
  name: "summary",
  group: "block",
  content: "inline*",
  parseHTML: [{ tag: "summary" }],
  renderHTML() {
    return ["summary", 0];
  },
});

const HiderBody = Node.create({
  name: "hiderBody",
  group: "block",
  content: "block+",
  parseHTML: [{ tag: "div.hider-body" }],
  renderHTML() {
    return ["div", { class: "hider-body" }, 0];
  },
});

const Details = Node.create({
  name: "details",
  group: "block",
  content: "block+",
  addAttributes() {
    return {
      open: {
        default: false,
        parseHTML: (element) => element.hasAttribute("open"),
        renderHTML: (attributes) => attributes.open ? { open: "" } : {},
      },
    };
  },
  parseHTML: [{ tag: "details" }],
  renderHTML: ({ node, HTMLAttributes }) => [
    "details",
    mergeAttributes(HTMLAttributes, { class: "hider" }),
    0,
  ],
  addCommands() {
    return {
      insertHider: () => ({ commands }) => commands.insertContent({
        type: "details",
        content: [
          { type: "summary", content: [{ type: "text", text: "Заголовок скрытого блока" }] },
          { type: "hiderBody", content: [{ type: "paragraph" }] },
        ],
      }),
    };
  },
});

function positiveSize(value, fallback) {
  const number = Number.parseInt(value, 10);
  return Number.isFinite(number) && number > 0 ? String(number) : String(fallback);
}

const WikiVideo = Node.create({
  name: "wikiVideo",
  group: "inline",
  inline: true,
  atom: true,
  selectable: true,
  addAttributes() {
    return {
      src: {
        default: null,
        parseHTML: (element) => safeContentUrl(element.getAttribute("src"), { embed: true }) || null,
        renderHTML: (attributes) => attributes.src ? { src: attributes.src } : {},
      },
      title: {
        default: "Видео",
        parseHTML: (element) => element.getAttribute("title") || "Видео",
        renderHTML: (attributes) => ({ title: attributes.title || "Видео" }),
      },
      width: {
        default: 550,
        parseHTML: (element) => positiveSize(element.getAttribute("width"), 550),
        renderHTML: (attributes) => ({ width: positiveSize(attributes.width, 550) }),
      },
      height: {
        default: 309,
        parseHTML: (element) => positiveSize(element.getAttribute("height"), 309),
        renderHTML: (attributes) => ({ height: positiveSize(attributes.height, 309) }),
      },
      class: {
        default: "wiki-video",
        parseHTML: (element) => element.classList.contains("wiki-video") ? "wiki-video" : "wiki-video",
        renderHTML: () => ({ class: "wiki-video" }),
      },
    };
  },
  parseHTML: [{
    tag: "iframe",
    getAttrs: (element) => safeContentUrl(element.getAttribute("src"), { embed: true }) ? {} : false,
  }],
  renderHTML({ node }) {
    return [
      "iframe",
      {
        src: node.attrs.src,
        title: node.attrs.title || "Видео",
        width: node.attrs.width,
        height: node.attrs.height,
        class: "wiki-video",
        sandbox: "allow-scripts allow-same-origin allow-presentation",
        allow: "autoplay; encrypted-media; fullscreen; picture-in-picture",
        allowfullscreen: "",
        referrerpolicy: "strict-origin-when-cross-origin",
      },
    ];
  },
});

export function wikiExtensions() {
  return [
    StarterKit.configure({
      heading: { levels: [2, 3, 4, 5, 6] },
      link: { openOnClick: false, autolink: true, defaultProtocol: "https" },
    }),
    WikiSpan,
    Details,
    Summary,
    HiderBody,
    WikiVideo,
    Image.configure({ allowBase64: false, inline: true }),
    Subscript,
    Superscript,
    TextStyle,
    Color,
    TextAlign.configure({ types: ["heading", "paragraph"], alignments: ["left", "center", "right", "justify"] }),
    TableKit.configure({
      table: { resizable: true, renderWrapper: true, HTMLAttributes: { class: "wiki-table-compact" } },
    }),
  ];
}
