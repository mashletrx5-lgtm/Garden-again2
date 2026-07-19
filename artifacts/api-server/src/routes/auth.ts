import { Router, type Request } from "express";

const router = Router();

const DISCORD_API = "https://discord.com/api/v10";
const DISCORD_SCOPES = "identify";

function getClientId() {
  const id = process.env["DISCORD_CLIENT_ID"];
  if (!id) throw new Error("DISCORD_CLIENT_ID is not set");
  return id;
}

function getClientSecret() {
  const s = process.env["DISCORD_CLIENT_SECRET"];
  if (!s) throw new Error("DISCORD_CLIENT_SECRET is not set");
  return s;
}

function getRedirectUri(req: Request): string {
  const explicit = process.env["DISCORD_REDIRECT_URI"];
  if (explicit) return explicit;

  const replitDomains = process.env["REPLIT_DOMAINS"];
  if (replitDomains) {
    const primary = replitDomains.split(",")[0]!.trim();
    return `https://${primary}/api/auth/callback`;
  }

  const proto = (req.headers["x-forwarded-proto"] as string | undefined) ?? "https";
  const host = req.headers.host ?? "localhost";
  return `${proto}://${host}/api/auth/callback`;
}

router.get("/auth/discord", (req, res) => {
  const params = new URLSearchParams({
    client_id: getClientId(),
    redirect_uri: getRedirectUri(req),
    response_type: "code",
    scope: DISCORD_SCOPES,
  });
  res.redirect(`https://discord.com/oauth2/authorize?${params}`);
});

router.get("/auth/callback", async (req, res) => {
  const { code } = req.query as { code?: string };
  if (!code) {
    res.status(400).json({ error: "Missing code parameter" });
    return;
  }

  try {
    const tokenRes = await fetch(`${DISCORD_API}/oauth2/token`, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        client_id: getClientId(),
        client_secret: getClientSecret(),
        grant_type: "authorization_code",
        code,
        redirect_uri: getRedirectUri(req),
      }),
    });

    if (!tokenRes.ok) {
      req.log.error({ status: tokenRes.status }, "Discord token exchange failed");
      res.redirect("/?error=auth_failed");
      return;
    }

    const tokenData = (await tokenRes.json()) as { access_token: string };

    const userRes = await fetch(`${DISCORD_API}/users/@me`, {
      headers: { Authorization: `Bearer ${tokenData.access_token}` },
    });

    if (!userRes.ok) {
      req.log.error({ status: userRes.status }, "Discord user fetch failed");
      res.redirect("/?error=auth_failed");
      return;
    }

    const user = (await userRes.json()) as {
      id: string;
      username: string;
      discriminator: string;
      avatar: string | null;
      global_name: string | null;
    };

    req.session.user = {
      id: user.id,
      username: user.username,
      discriminator: user.discriminator,
      avatar: user.avatar,
      globalName: user.global_name,
    };

    res.redirect("/");
  } catch (err) {
    req.log.error({ err }, "Auth callback error");
    res.redirect("/?error=auth_failed");
  }
});

router.get("/auth/me", (req, res) => {
  if (!req.session.user) {
    res.status(401).json({ error: "Not authenticated" });
    return;
  }
  res.json(req.session.user);
});

router.post("/auth/logout", (req, res) => {
  req.session.destroy(() => {
    res.json({ status: "ok" });
  });
});

export default router;
