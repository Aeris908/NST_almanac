<script setup lang="ts">
import Image from "@tiptap/extension-image"
import { Table, TableCell, TableHeader, TableRow } from "@tiptap/extension-table"
import TextAlign from "@tiptap/extension-text-align"
import StarterKit from "@tiptap/starter-kit"
import { EditorContent, useEditor } from "@tiptap/vue-3"
import { ref, watch } from "vue"

const props = defineProps<{ modelValue: string, editable: boolean }>()
const emit = defineEmits<{ "update:modelValue": [value: string] }>()
const revision = ref(0)
const fileInput = ref<HTMLInputElement | null>(null)
const uploading = ref(false)
const uploadError = ref("")

async function uploadImage(file: File) {
  if (!file.type.startsWith("image/")) {
    uploadError.value = "Можно загрузить только картинку"
    return
  }
  uploading.value = true
  uploadError.value = ""
  try {
    const body = new FormData()
    body.append("file", file)
    const response = await fetch("/api/admin/images", { method: "POST", credentials: "include", body })
    const data = await response.json().catch(() => ({})) as { url?: string, statusMessage?: string, message?: string }
    if (!response.ok || !data.url) throw new Error(data.statusMessage || data.message || "Не удалось загрузить картинку")
    editor.value?.chain().focus().setImage({ src: data.url, alt: file.name }).run()
  } catch (cause) {
    uploadError.value = cause instanceof Error ? cause.message : "Не удалось загрузить картинку"
  } finally {
    uploading.value = false
  }
}

function takeImages(files: FileList | File[] | null | undefined) {
  const images = [...(files || [])].filter((file) => file.type.startsWith("image/"))
  if (!images.length) return false
  for (const file of images) uploadImage(file)
  return true
}

const editor = useEditor({
  content: props.modelValue || "",
  editable: props.editable,
  extensions: [
    StarterKit.configure({
      heading: { levels: [2, 3, 4] },
      link: { openOnClick: false, autolink: true },
    }),
    Image.configure({ allowBase64: false }),
    TextAlign.configure({
      types: ["heading", "paragraph", "image"],
      alignments: ["left", "center", "right"],
    }),
    Table.configure({ resizable: true }),
    TableRow,
    TableHeader,
    TableCell,
  ],
  editorProps: {
    handlePaste: (_view, event) => takeImages(event.clipboardData?.files),
    handleDrop: (_view, event) => {
      const inserted = takeImages(event.dataTransfer?.files)
      if (inserted) event.preventDefault()
      return inserted
    },
  },
  onUpdate: ({ editor }) => emit("update:modelValue", editor.getHTML()),
  onTransaction: () => {
    revision.value += 1
  },
})

watch(() => props.editable, (value) => editor.value?.setEditable(value))

function active(name: string, attrs?: Record<string, unknown>) {
  revision.value
  return editor.value?.isActive(name, attrs) ?? false
}

function aligned(value: "left" | "center" | "right") {
  revision.value
  const current = editor.value
  if (!current) return false
  if (current.isActive({ textAlign: value })) return true
  if (value !== "left") return false
  const inBlock = current.isActive("paragraph") || current.isActive("heading") || current.isActive("image")
  return inBlock && !current.isActive({ textAlign: "center" }) && !current.isActive({ textAlign: "right" })
}

function can(command: "insertTable" | "addColumnAfter" | "deleteColumn" | "addRowAfter" | "deleteRow" | "deleteTable") {
  revision.value
  const current = editor.value
  if (!current) return false
  if (command === "insertTable") return current.can().insertTable({ rows: 3, cols: 3, withHeaderRow: true })
  return current.can()[command]()
}

function onFile(event: Event) {
  const input = event.target as HTMLInputElement
  takeImages(input.files)
  input.value = ""
}

function setLink() {
  const current = editor.value
  if (!current) return
  const previous = String(current.getAttributes("link").href || "")
  const href = window.prompt("Адрес ссылки", previous)
  if (href === null) return
  if (!href.trim()) {
    current.chain().focus().extendMarkRange("link").unsetLink().run()
    return
  }
  current.chain().focus().extendMarkRange("link").setLink({ href: href.trim() }).run()
}
</script>

<template>
  <div class="tiptap-wrap">
    <div v-if="editable" class="tiptap-toolbar">
      <div class="tiptap-group">
        <button type="button" :class="{ active: active('bold') }" @click="editor?.chain().focus().toggleBold().run()">Жирный</button>
        <button type="button" :class="{ active: active('italic') }" @click="editor?.chain().focus().toggleItalic().run()">Курсив</button>
        <button type="button" :class="{ active: active('strike') }" @click="editor?.chain().focus().toggleStrike().run()">Зачёркнутый</button>
      </div>
      <div class="tiptap-group">
        <button type="button" :class="{ active: aligned('left') }" @mousedown.prevent @click="editor?.chain().focus().setTextAlign('left').run()">Слева</button>
        <button type="button" :class="{ active: aligned('center') }" @mousedown.prevent @click="editor?.chain().focus().setTextAlign('center').run()">По центру</button>
        <button type="button" :class="{ active: aligned('right') }" @mousedown.prevent @click="editor?.chain().focus().setTextAlign('right').run()">Справа</button>
      </div>
      <div class="tiptap-group">
        <button type="button" :class="{ active: active('heading', { level: 2 }) }" @click="editor?.chain().focus().toggleHeading({ level: 2 }).run()">H2</button>
        <button type="button" :class="{ active: active('heading', { level: 3 }) }" @click="editor?.chain().focus().toggleHeading({ level: 3 }).run()">H3</button>
      </div>
      <div class="tiptap-group">
        <button type="button" :class="{ active: active('bulletList') }" @click="editor?.chain().focus().toggleBulletList().run()">Список</button>
        <button type="button" :class="{ active: active('orderedList') }" @click="editor?.chain().focus().toggleOrderedList().run()">1.</button>
      </div>
      <div class="tiptap-group">
        <button type="button" :class="{ active: active('blockquote') }" @click="editor?.chain().focus().toggleBlockquote().run()">Цитата</button>
      </div>
      <div class="tiptap-group">
        <button type="button" :class="{ active: active('link') }" @click="setLink">Ссылка</button>
      </div>
      <div class="tiptap-group">
        <button type="button" :disabled="uploading" @click="fileInput?.click()">{{ uploading ? "Загрузка…" : "Картинка" }}</button>
        <input ref="fileInput" class="file-input" type="file" accept="image/jpeg,image/png,image/gif,image/webp" @change="onFile">
      </div>
      <div class="tiptap-group">
        <button type="button" :disabled="!can('insertTable')" @click="editor?.chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run()">Таблица</button>
        <template v-if="active('table')">
          <button type="button" :disabled="!can('addColumnAfter')" @click="editor?.chain().focus().addColumnAfter().run()">Столбец</button>
          <button type="button" :disabled="!can('deleteColumn')" @click="editor?.chain().focus().deleteColumn().run()">Убрать столбец</button>
          <button type="button" :disabled="!can('addRowAfter')" @click="editor?.chain().focus().addRowAfter().run()">Строка</button>
          <button type="button" :disabled="!can('deleteRow')" @click="editor?.chain().focus().deleteRow().run()">Убрать строку</button>
          <button type="button" :disabled="!can('deleteTable')" @click="editor?.chain().focus().deleteTable().run()">Удалить таблицу</button>
        </template>
      </div>
    </div>
    <p v-if="uploadError" class="upload-error">{{ uploadError }}</p>
    <EditorContent :editor="editor" />
  </div>
</template>
