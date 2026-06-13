module.exports = {
  apps: [
    {
      name: 'image-api',
      script: '/Users/mac/Library/Python/3.9/bin/uvicorn',
      args: 'main:app --host 0.0.0.0 --port 8000',
      cwd: '/Users/mac/Documents/Codex/2026-06-12/new-chat-2/image-api',
      interpreter: 'python3',
      watch: false,
      max_restarts: 10,
      restart_delay: 3000,
      env: {
        DOMAIN: 'https://imgpro.xyz',
        RAPIDAPI_PROXY_SECRET: 'rpsec_w9kL4mX7pQ2tR8vB6nH3jF5c',
        STRIPE_SECRET_KEY: 'sk_test_51ThSbmFuLe1F3G6nciSUiTPVRBQn0YFffjOOjcPmm6gDMSsuL9QpIK6HKUarY364nelsefrn493jd3bSxmk4G3000082iU1vCy',
        STRIPE_WEBHOOK_SECRET: 'whsec_HcyV4LlO3tCZ7QNN52hA7dVSk1kZhmcb',
      }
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
