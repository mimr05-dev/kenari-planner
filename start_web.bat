@echo off
rem Starts the planner screens (Nuxt 4) on http://localhost:3001. Needs the backend running.
cd /d "%~dp0web"
if not exist node_modules call npm install
npm run dev
