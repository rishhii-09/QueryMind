import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        canvas: "#0b0f14",
        panel: "#11161d",
        border: "#1f2937",
        emerald: "#10b981",
        indigo: "#6366f1",
      },
    },
  },
  plugins: [],
};

export default config;
