import type { ReactNode } from 'react'

/**
 * Inline stroke icons for the compact history actions. The project has no icon
 * package, so every icon is a 24×24 stroke path that inherits the text color.
 */
function Icon({ children }: { children: ReactNode }) {
  return (
    <svg
      aria-hidden="true"
      fill="none"
      focusable="false"
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
      strokeWidth={2}
      viewBox="0 0 24 24"
    >
      {children}
    </svg>
  )
}

/** 回退到此：one step back along the current line. */
export function UndoIcon() {
  return (
    <Icon>
      <path d="M9 14 4 9l5-5" />
      <path d="M4 9h9a6 6 0 0 1 0 12h-3" />
    </Icon>
  )
}

/** 回退到本轮之前：rewind to the node before the round. */
export function RewindIcon() {
  return (
    <Icon>
      <path d="M11 19 4 12l7-7" />
      <path d="M20 19l-7-7 7-7" />
    </Icon>
  )
}

/** 从此分支 / 保留为线路：fork the node into a new line. */
export function BranchIcon() {
  return (
    <Icon>
      <circle cx="6" cy="6" r="2.5" />
      <circle cx="6" cy="18" r="2.5" />
      <circle cx="18" cy="8" r="2.5" />
      <path d="M6 8.5v7" />
      <path d="M18 10.5V12a5 5 0 0 1-5 5H8.5" />
    </Icon>
  )
}

/** 创建并切换：confirm the new line. */
export function CheckIcon() {
  return (
    <Icon>
      <path d="M5 13l4 4L19 7" />
    </Icon>
  )
}

/** 取消 / 关闭。 */
export function CloseIcon() {
  return (
    <Icon>
      <path d="M6 6l12 12" />
      <path d="M18 6 6 18" />
    </Icon>
  )
}

/** 清理历史 / 执行清理。 */
export function TrashIcon() {
  return (
    <Icon>
      <path d="M4 7h16" />
      <path d="M9 7V4h6v3" />
      <path d="M6 7l1 13h10l1-13" />
      <path d="M10 11v6" />
      <path d="M14 11v6" />
    </Icon>
  )
}

/** 编辑并重发：rewrite the input and replay it from before the node. */
export function EditIcon() {
  return (
    <Icon>
      <path d="M4 20h4L19 9a2.1 2.1 0 0 0-3-3L5 17v3z" />
      <path d="m14 6 3 3" />
    </Icon>
  )
}

/** 返回剧情。 */
export function BackIcon() {
  return (
    <Icon>
      <path d="M19 12H5" />
      <path d="M11 18l-6-6 6-6" />
    </Icon>
  )
}
