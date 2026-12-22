// Dhanyaatra settings.
// Leave both values empty to run in DEMO mode (any email/password opens a demo account, nothing is saved online).
// To use real accounts, paste your Supabase project URL and "anon public" key here (Supabase → Project Settings → API).
// The anon key is safe to publish: the database rules in supabase/schema.sql decide what each user can see.
window.DY_CONFIG = {
  supabaseUrl: "https://flmeekrjwmuzffayalya.supabase.co",
  supabaseAnonKey: "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6ImZsbWVla3Jqd211emZmYXlhbHlhIiwicm9sZSI6ImFub24iLCJpYXQiOjE3OTU3NjQ1MzUsImV4cCI6MjExMTM0MDUzNX0.YiyJn7A03LhD88zarU_DSYrKzoOcnsHu1-kTbgTTv6o",
  // Set to true after Google sign-in is switched on in Supabase (Authentication → Sign In / Providers → Google)
  googleSignIn: true,
  // Username of your Telegram bot from @BotFather, without the @ (e.g. "DhanyaatraAlertsBot"). Leave empty until the bot is made.
  telegramBot: "DhanyaatraAlertsBot",
  // Bot protection: Cloudflare Turnstile SITE key (public). Leave empty to switch it off. The SECRET key goes only into
  // Supabase → Authentication → Attack Protection → CAPTCHA (never here). Add the site key first, then switch it on in Supabase.
  turnstileSiteKey: "0x4AAAAAAG75JlQU63Eye7RI"
};
