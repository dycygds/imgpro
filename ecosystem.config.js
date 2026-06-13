module.exports = {
  apps: [
    {
      name: 'image-api',
      script: 'start.sh',
       cwd: '/Users/mac/Documents/Codex/2026-06-12/new-chat-2/image-api',
      watch: false,
      max_restarts: 10,
      restart_delay: 3000,
      // Env vars are loaded from .env file via load_dotenv() in main.py
    },
    {
      name: 'cf-tunnel',
      script: '/Users/mac/.local/bin/cloudflared',
      args: 'tunnel run image-api',
      cwd: '/Users/mac/Documents/Codex/2026-06-12/new-chat-2/image-api',
      watch: false,
      max_restarts: 10,
      restart_delay: 3000,
    }
  ]
};
