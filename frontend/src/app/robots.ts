import type { MetadataRoute } from "next";

const BASE = "https://app.rxvision.gr";

// Γνωστοί crawlers/agents εταιρειών AI (εκπαίδευση, αναζήτηση, «πράκτορες» για λογαριασμό χρήστη).
const AI_AGENTS = [
  "GPTBot", "ChatGPT-User", "OAI-SearchBot", "ClaudeBot", "Claude-User", "Claude-SearchBot", "Claude-Web",
  "anthropic-ai", "PerplexityBot", "Perplexity-User", "Google-Extended", "GoogleOther", "CCBot", "Bytespider",
  "Amazonbot", "Applebot-Extended", "meta-externalagent", "FacebookBot", "cohere-ai", "Diffbot", "YouBot",
  "MistralAI-User", "DuckAssistBot",
];

// The app is mostly an authenticated SaaS — only the public surface is indexable; the
// tenant/admin areas and the API are disallowed.
export default function robots(): MetadataRoute.Robots {
  return {
    rules: [
      // Πολιτική «καμία χρήση AI» (02/12/2026): crawlers & agents τεχνητής νοημοσύνης — ΤΙΠΟΤΑ.
      { userAgent: AI_AGENTS, disallow: ["/"] },
      {
        userAgent: "*",
        allow: ["/", "/login", "/register", "/forgot-password", "/privacy", "/terms"],
        disallow: [
          "/dashboard", "/prescriptions", "/doctors", "/patients", "/icd10", "/profitability",
          "/future", "/orders", "/closing", "/pharmacyone", "/advisor", "/nutrition",
          "/settings", "/account", "/onboarding", "/admin", "/api",
        ],
      },
    ],
    sitemap: `${BASE}/sitemap.xml`,
  };
}
