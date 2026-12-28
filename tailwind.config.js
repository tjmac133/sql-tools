const withVar = (name) => `rgb(var(--c-${name}) / <alpha-value>)`;

/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      fontFamily: {
        mono: ['JetBrains Mono', 'Menlo', 'Monaco', 'Consolas', 'monospace'],
      },
      colors: {
        slate: {
          50: withVar('slate-50'),
          100: withVar('slate-100'),
          200: withVar('slate-200'),
          300: withVar('slate-300'),
          400: withVar('slate-400'),
          500: withVar('slate-500'),
          600: withVar('slate-600'),
          700: withVar('slate-700'),
          800: withVar('slate-800'),
          900: withVar('slate-900'),
          950: withVar('slate-950'),
        },
        sky: {
          200: withVar('sky-200'),
          300: withVar('sky-300'),
          400: withVar('sky-400'),
          500: withVar('sky-500'),
          600: withVar('sky-600'),
          700: withVar('sky-700'),
        },
        emerald: {
          200: withVar('emerald-200'),
          300: withVar('emerald-300'),
          400: withVar('emerald-400'),
          500: withVar('emerald-500'),
          600: withVar('emerald-600'),
          700: withVar('emerald-700'),
        },
        amber: {
          200: withVar('amber-200'),
          300: withVar('amber-300'),
          400: withVar('amber-400'),
          500: withVar('amber-500'),
          600: withVar('amber-600'),
          700: withVar('amber-700'),
        },
        rose: {
          200: withVar('rose-200'),
          300: withVar('rose-300'),
          400: withVar('rose-400'),
          500: withVar('rose-500'),
          600: withVar('rose-600'),
          700: withVar('rose-700'),
        },
        indigo: {
          200: withVar('indigo-200'),
          300: withVar('indigo-300'),
          400: withVar('indigo-400'),
          500: withVar('indigo-500'),
          600: withVar('indigo-600'),
        },
      },
    },
  },
  plugins: [],
};
