/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        gray: {
          50: "rgb(var(--g-50) / <alpha-value>)",
          100: "rgb(var(--g-100) / <alpha-value>)",
          200: "rgb(var(--g-200) / <alpha-value>)",
          300: "rgb(var(--g-300) / <alpha-value>)",
          400: "rgb(var(--g-400) / <alpha-value>)",
          500: "rgb(var(--g-500) / <alpha-value>)",
          600: "rgb(var(--g-600) / <alpha-value>)",
          700: "rgb(var(--g-700) / <alpha-value>)",
          800: "rgb(var(--g-800) / <alpha-value>)",
          900: "rgb(var(--g-900) / <alpha-value>)",
          950: "rgb(var(--g-950) / <alpha-value>)",
        },
        brand: {
          50:  "#f5f3ff",
          100: "#ede9fe",
          200: "#ddd6fe",
          300: "#c4b5fd",
          400: "#a78bfa",
          500: "#7c3aed",
          600: "#6d28d9",
          700: "#5b21b6",
          900: "#1e0a3c",
        },
        surface: {
          0:   "#060B18",
          50:  "#080E1E",
          100: "#0D1526",
          200: "#111C32",
          300: "#1A2640",
          400: "#243352",
        },
        data: {
          cyan:   "#06B6D4",
          violet: "#A78BFA",
          amber:  "#F59E0B",
          emerald:"#10B981",
          rose:   "#F43F5E",
        },
      },
      fontFamily: {
        mono: ["JetBrains Mono", "Fira Code", "ui-monospace", "monospace"],
        sans: ["Inter", "ui-sans-serif", "system-ui", "sans-serif"],
      },
      backgroundImage: {
        "glow-violet": "radial-gradient(ellipse 60% 40% at 50% 0%, rgba(124,58,237,0.15) 0%, transparent 70%)",
        "glow-cyan":   "radial-gradient(ellipse 40% 60% at 100% 50%, rgba(6,182,212,0.08) 0%, transparent 60%)",
        "card-shine":  "linear-gradient(135deg, rgba(255,255,255,0.03) 0%, transparent 50%)",
      },
      boxShadow: {
        "glow-violet": "0 0 20px rgba(124,58,237,0.4), 0 0 60px rgba(124,58,237,0.1)",
        "glow-cyan":   "0 0 20px rgba(6,182,212,0.3)",
        "card":        "0 1px 3px rgba(0,0,0,0.5), inset 0 1px 0 rgba(255,255,255,0.03)",
      },
      animation: {
        "pulse-slow": "pulse 3s cubic-bezier(0.4,0,0.6,1) infinite",
      },
    },
  },
  plugins: [],
};
