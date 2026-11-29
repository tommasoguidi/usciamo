/** @type {import('tailwindcss').Config} */
// The creator panel's palette. Keep it in sync with the CDN fallback config in
// src/usciamo/webapp/pages/base.html. Invite templates do not use it: each one
// ships its own styles.
module.exports = {
  content: ["./src/usciamo/webapp/pages/**/*.html"],
  theme: {
    extend: {
      colors: {
        bg: "#fff6f8", // page background, cipria
        surface: "#ffffff", // cards and bars
        ink: "#3d2335", // text, prugna
        muted: "#7a5a6c", // secondary text (6:1 on white)
        line: "#f6d3de", // borders and dividers
        primary: "#c2185b", // links, active tab, focus rings (5.9:1 on white)
        blush: "#f9a8c7", // primary buttons, with ink text
        accent: "#e8457e", // logo and hearts, decorative only
        lavender: "#ece6fd",
        peach: "#ffe8d6",
        mint: "#d5f5e3",
      },
      fontFamily: {
        sans: ["ui-rounded", "Nunito", "system-ui", "-apple-system", "sans-serif"],
      },
    },
  },
  plugins: [require("@tailwindcss/forms")],
};
