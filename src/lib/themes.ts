export type ThemeId =
  | 'midnight'
  | 'warm-espresso'
  | 'warm-paper'
  | 'sunset-sand'
  | 'eye-care-sage'
  | 'daylight-clean';

export interface ThemeDefinition {
  id: ThemeId;
  name: string;
  description: string;
  mode: 'dark' | 'light';
  group: 'warm' | 'classic';
  /** Preview swatches: [background, surface, accent, text] */
  swatches: [string, string, string, string];
}

export const THEMES: ThemeDefinition[] = [
  {
    id: 'warm-paper',
    name: '暖纸米白',
    description: '柔和米白纸张底色 + 深咖高对比文字',
    mode: 'light',
    group: 'warm',
    swatches: ['#faf6ef', '#f1e8d9', '#b45309', '#1c1510'],
  },
  {
    id: 'sunset-sand',
    name: '日落暖杏',
    description: '温暖杏仁底色 + 焦糖橙高亮',
    mode: 'light',
    group: 'warm',
    swatches: ['#fdf7f1', '#f6e9dc', '#c2410c', '#231610'],
  },
  {
    id: 'warm-espresso',
    name: '暖咖暗夜',
    description: '深焙暖咖暗色 + 琥珀金点缀，夜间护眼',
    mode: 'dark',
    group: 'warm',
    swatches: ['#181411', '#231d18', '#f59e0b', '#fbf5ec'],
  },
  {
    id: 'eye-care-sage',
    name: '护眼松绿',
    description: '淡雅豆沙松绿底色 + 深墨绿文字',
    mode: 'light',
    group: 'classic',
    swatches: ['#f2f6f0', '#e5ede2', '#047857', '#132118'],
  },
  {
    id: 'daylight-clean',
    name: '晴空浅灰',
    description: '清爽明亮浅色 + 深石板高对比文字',
    mode: 'light',
    group: 'classic',
    swatches: ['#f8fafc', '#eef2f6', '#0284c7', '#0f172a'],
  },
  {
    id: 'midnight',
    name: '深海暗夜',
    description: '经典深蓝石板暗色（默认）',
    mode: 'dark',
    group: 'classic',
    swatches: ['#020617', '#0f172a', '#0284c7', '#f1f5f9'],
  },
];

export const THEME_STORAGE_KEY = 'sql_tools_theme';

export function getSavedTheme(): ThemeId {
  try {
    const saved = localStorage.getItem(THEME_STORAGE_KEY) as ThemeId | null;
    if (saved && THEMES.some((t) => t.id === saved)) {
      return saved;
    }
  } catch {
    // ignore storage errors
  }
  return 'midnight';
}

export function applyTheme(themeId: ThemeId): ThemeDefinition {
  const def = THEMES.find((t) => t.id === themeId) || THEMES[THEMES.length - 1];
  const root = document.documentElement;
  root.setAttribute('data-theme', def.id);
  root.setAttribute('data-theme-mode', def.mode);
  if (def.mode === 'dark') {
    root.classList.add('dark');
  } else {
    root.classList.remove('dark');
  }
  try {
    localStorage.setItem(THEME_STORAGE_KEY, def.id);
  } catch {
    // ignore storage errors
  }
  return def;
}
