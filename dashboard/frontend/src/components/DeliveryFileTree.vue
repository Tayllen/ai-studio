<script setup lang="ts">
import { computed, reactive } from 'vue'

const props = defineProps<{
  files: { path: string; bytes: number; sha256: string }[]
  selectedPath: string
}>()
const emit = defineEmits<{ select: [path: string] }>()

type Directory = {
  folders: Map<string, Directory>
  files: Map<string, string>
}
type Row = { name: string; path: string; depth: number; directory: boolean }

function createDirectory(): Directory {
  return { folders: new Map(), files: new Map() }
}

const collapsed = reactive(new Set<string>())
const tree = computed(() => {
  const root = createDirectory()
  for (const { path } of props.files) {
    const parts = path.split('/')
    const name = parts.pop()
    if (!name) continue

    let parent = root
    for (const part of parts) {
      let child = parent.folders.get(part)
      if (!child) {
        child = createDirectory()
        parent.folders.set(part, child)
      }
      parent = child
    }
    parent.files.set(path, name)
  }
  return root
})

const rows = computed(() => {
  const result: Row[] = []
  function visit(parent: Directory, prefix: string, depth: number) {
    for (const [name, child] of parent.folders) {
      const path = prefix + name
      result.push({ name, path, depth, directory: true })
      if (!collapsed.has(path)) visit(child, `${path}/`, depth + 1)
    }
    for (const [path, name] of parent.files) {
      result.push({ name, path, depth, directory: false })
    }
  }
  visit(tree.value, '', 0)
  return result
})

function toggle(path: string) {
  if (!collapsed.delete(path)) collapsed.add(path)
}
</script>

<template>
  <div class="delivery-tree">
    <ul v-if="rows.length" aria-label="交付文件">
      <li
        v-for="row in rows"
        :key="`${row.directory ? 'dir' : 'file'}:${row.path}`"
        :style="{ '--indent': `${row.depth * 14}px` }"
      >
        <button
          v-if="row.directory"
          type="button"
          :title="row.path"
          :aria-label="`目录 ${row.path}`"
          :aria-expanded="!collapsed.has(row.path)"
          @click="toggle(row.path)"
        >
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m6 3.5 4.5 4.5L6 12.5" /></svg>
          <span>{{ row.name }}</span>
        </button>
        <button
          v-else
          type="button"
          :title="row.path"
          :aria-label="`选择文件 ${row.path}`"
          :aria-current="row.path === selectedPath ? 'true' : undefined"
          @click="emit('select', row.path)"
        >
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="M3 1.5h6l4 4v9H3zM9 1.5v4h4" />
          </svg>
          <span>{{ row.name }}</span>
        </button>
      </li>
    </ul>
    <p v-else>暂无交付文件</p>
  </div>
</template>

<style scoped>
.delivery-tree {
  box-sizing: border-box;
  min-width: 0;
  min-height: 0;
  max-height: min(60vh, 32rem);
  overflow: hidden auto;
  padding: 5px;
  border: 1px solid #253044;
  border-radius: 8px;
  background: #0b1320;
  color: #e7eef8;
  scrollbar-width: thin;
  scrollbar-color: #35435b transparent;
}

ul { margin: 0; padding: 0; list-style: none; }
p { margin: 18px 0; color: #a4b1c4; font-size: 13px; text-align: center; }

button {
  display: flex;
  align-items: center;
  gap: 7px;
  box-sizing: border-box;
  width: 100%;
  min-height: 32px;
  padding: 6px 8px;
  padding-inline-start: calc(8px + min(var(--indent), 30%));
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: inherit;
  font: 12.5px/1.5 ui-monospace, SFMono-Regular, Consolas, monospace;
  text-align: start;
  cursor: pointer;
}

span { min-width: 0; overflow-wrap: anywhere; white-space: pre-wrap; }
svg {
  flex: 0 0 15px;
  width: 15px;
  height: 15px;
  fill: none;
  stroke: #a4b1c4;
  stroke-width: 1.4;
  stroke-linecap: round;
  stroke-linejoin: round;
}

button[aria-expanded] { font-weight: 600; }
button[aria-expanded] svg { stroke: #80adf8; }
button[aria-expanded='true'] svg { transform: rotate(90deg); }
button:hover { background: #162236; }
button[aria-current='true'] {
  background: #192e4b;
  color: #80adf8;
  box-shadow: inset 2px 0 #80adf8;
}
button[aria-current='true'] svg { stroke: currentColor; }
button:focus-visible { outline: 2px solid #80adf8; outline-offset: -2px; }

@media (pointer: coarse) {
  button { min-height: 40px; }
}
</style>
