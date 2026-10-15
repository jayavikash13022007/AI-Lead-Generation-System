/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        brand: {
          50: '#f0f7ff',
          100: '#e0effe',
          200: '#b9dffe',
          300: '#7cc2fd',
          400: '#36a2fc',
          550: '#0c84eb',
          500: '#0284c7', // Slate/Sky accent
          600: '#026fa8',
          700: '#0369a1',
          800: '#075985',
          900: '#0c4a6e',
        },
        darkbg: {
          50: '#1e293b',
          100: '#0f172a',
          200: '#0b0f19',
        }
      },
      fontFamily: {
        sans: ['Inter', 'sans-serif'],
      }
    },
  },
  plugins: [],
}
