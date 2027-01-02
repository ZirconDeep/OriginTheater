import type { ReactNode } from 'react'

/**
 * Inline 24x24 linear stroke icons. Keeping icons in one zero-dependency module
 * guarantees consistent stroke weight and lets every theme recolor them via
 * `currentColor`.
 */
function Icon({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <svg
      aria-hidden="true"
      className={className}
      fill="none"
      focusable="false"
      height="1em"
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
      strokeWidth={1.85}
      viewBox="0 0 24 24"
      width="1em"
    >
      {children}
    </svg>
  )
}

type IconProps = { className?: string }

/** Brand mark: symmetrical interlocked O + T monogram. */
export function BrandIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="M6.2 6.2a8.2 8.2 0 0 1 11.6 0" />
      <path d="M3.8 12.2a8.2 8.2 0 0 0 5.2 7.4" />
      <path d="M20.2 12.2a8.2 8.2 0 0 1-5.2 7.4" />
      <path d="M4.5 9.2h15" />
      <path d="M12 9.2v11.2" />
    </Icon>
  )
}

/** 世界列表 */
export function WorldsIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <circle cx="12" cy="12" r="9" />
      <path d="M3.6 9h16.8" />
      <path d="M3.6 15h16.8" />
      <path d="M12 3a13.5 13.5 0 0 1 0 18" />
      <path d="M12 3a13.5 13.5 0 0 0 0 18" />
    </Icon>
  )
}

/** 模型设置 */
export function ModelsIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <line x1="4" y1="7" x2="7" y2="7" />
      <circle cx="9" cy="7" r="2" />
      <line x1="11" y1="7" x2="20" y2="7" />
      <line x1="4" y1="12" x2="13" y2="12" />
      <circle cx="15" cy="12" r="2" />
      <line x1="17" y1="12" x2="20" y2="12" />
      <line x1="4" y1="17" x2="8" y2="17" />
      <circle cx="10" cy="17" r="2" />
      <line x1="12" y1="17" x2="20" y2="17" />
    </Icon>
  )
}

/** 提示词 */
export function PromptsIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
      <path d="M14 3v5h5" />
      <path d="M9 13h6" />
      <path d="M9 17h4" />
    </Icon>
  )
}

/** 插件 */
export function PluginsIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="M12 3l7.5 4.3v9.4L12 21l-7.5-4.3V7.3z" />
      <path d="M12 12l7.5-4.3" />
      <path d="M12 12v9" />
      <path d="M12 12L4.5 7.7" />
    </Icon>
  )
}

/** 外观 */
export function PaletteIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="M12 3a9 9 0 0 0 0 18h1.4a2.2 2.2 0 0 0 1.6-3.7 1.8 1.8 0 0 1 1.3-3h1.8A3.9 3.9 0 0 0 21 10.5C21 6.3 17 3 12 3z" />
      <circle cx="8" cy="10" r="1" fill="currentColor" stroke="none" />
      <circle cx="11.5" cy="7.5" r="1" fill="currentColor" stroke="none" />
      <circle cx="15.5" cy="9" r="1" fill="currentColor" stroke="none" />
      <circle cx="8.5" cy="14" r="1" fill="currentColor" stroke="none" />
    </Icon>
  )
}

/** 版本更新 / 刷新 */
export function RefreshIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="M20 11a8 8 0 0 0-14.5-4.6L4 8" />
      <path d="M4 4v4h4" />
      <path d="M4 13a8 8 0 0 0 14.5 4.6L20 16" />
      <path d="M20 20v-4h-4" />
    </Icon>
  )
}

/** 世界状态 */
export function StateIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="M12 3l8 4.5-8 4.5-8-4.5z" />
      <path d="M4 12l8 4.5 8-4.5" />
      <path d="M4 16.5l8 4.5 8-4.5" />
    </Icon>
  )
}

/** 世界历史 */
export function HistoryIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="M3 12a9 9 0 1 0 3-6.7L3 8" />
      <path d="M3 3v5h5" />
      <path d="M12 7v5l3 2" />
    </Icon>
  )
}

/** 模式切换 */
export function ModeIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 3.5a8.5 8.5 0 0 1 0 17z" fill="currentColor" stroke="none" opacity="0.75" />
    </Icon>
  )
}

/** 浅色 */
export function SunIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2.5v2" />
      <path d="M12 19.5v2" />
      <path d="M4.9 4.9l1.4 1.4" />
      <path d="M17.7 17.7l1.4 1.4" />
      <path d="M2.5 12h2" />
      <path d="M19.5 12h2" />
      <path d="M4.9 19.1l1.4-1.4" />
      <path d="M17.7 6.3l1.4-1.4" />
    </Icon>
  )
}

/** 深色 */
export function MoonIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z" />
    </Icon>
  )
}

/** 跟随系统 */
export function MonitorIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <rect x="3" y="4" width="18" height="12" rx="2" />
      <path d="M8 20h8" />
      <path d="M12 16v4" />
    </Icon>
  )
}

/** 导演抽屉 */
export function PanelRightIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <rect x="3" y="4" width="18" height="16" rx="2.5" />
      <path d="M15 4v16" />
    </Icon>
  )
}

/** 新建 / 放大 */
export function PlusIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="M12 5v14" />
      <path d="M5 12h14" />
    </Icon>
  )
}

/** 缩小 */
export function MinusIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="M5 12h14" />
    </Icon>
  )
}

/** 重置视图 / 居中定位 */
export function CrosshairIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <circle cx="12" cy="12" r="6" />
      <path d="M12 2v4" />
      <path d="M12 18v4" />
      <path d="M2 12h4" />
      <path d="M18 12h4" />
    </Icon>
  )
}

/** 发送 / 推进 */
export function SendIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="M12 19V5" />
      <path d="M6 11l6-6 6 6" />
    </Icon>
  )
}

/** 回退到此：one step back along the current line. */
export function UndoIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="M9 14 4 9l5-5" />
      <path d="M4 9h9a6 6 0 0 1 0 12h-3" />
    </Icon>
  )
}

/** 回退到本轮之前：rewind to the node before the round. */
export function RewindIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="M11 19 4 12l7-7" />
      <path d="M20 19l-7-7 7-7" />
    </Icon>
  )
}

/** 从此分支 / 保留为线路：fork the node into a new line. */
export function BranchIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <circle cx="6" cy="6" r="2.5" />
      <circle cx="6" cy="18" r="2.5" />
      <circle cx="18" cy="8" r="2.5" />
      <path d="M6 8.5v7" />
      <path d="M18 10.5V12a5 5 0 0 1-5 5H8.5" />
    </Icon>
  )
}

/** 创建并切换：confirm the new line. */
export function CheckIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="M5 13l4 4L19 7" />
    </Icon>
  )
}

/** 取消 / 关闭。 */
export function CloseIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="M6 6l12 12" />
      <path d="M18 6 6 18" />
    </Icon>
  )
}

/** 清理历史 / 执行清理。 */
export function TrashIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="M4 7h16" />
      <path d="M9 7V4h6v3" />
      <path d="M6 7l1 13h10l1-13" />
      <path d="M10 11v6" />
      <path d="M14 11v6" />
    </Icon>
  )
}

/** 编辑并重发：rewrite the input and replay it from before the node. */
export function EditIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="M4 20h4L19 9a2.1 2.1 0 0 0-3-3L5 17v3z" />
      <path d="m14 6 3 3" />
    </Icon>
  )
}

/** 返回剧情。 */
export function BackIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="M19 12H5" />
      <path d="M11 18l-6-6 6-6" />
    </Icon>
  )
}

/** 展开 / 收起。 */
export function ChevronDownIcon({ className }: IconProps = {}) {
  return (
    <Icon className={className}>
      <path d="m6 9 6 6 6-6" />
    </Icon>
  )
}
