# Mail and domain-verification records for chrismiller.xyz.
#
# Mail is Fastmail (messagingengine.com). These records existed by hand before
# this module and are adopted via imports.tf — see README. Two of them were
# wrong when adopted, and are corrected here:
#
#   1. MX pointed at in1/in2-smtp; Fastmail's current hosts are us1/us2-smtp.
#   2. The DKIM CNAMEs were `proxied = true`, which BREAKS them — Cloudflare
#      answers with its own anycast IPs instead of the fmhosted.com target, so
#      nothing can fetch the public key and DKIM never verifies. Fastmail's
#      setup instructions call this out ("disable Cloudflare Proxy"). With
#      DMARC at p=reject, unsigned mail is a deliverability problem.
#
# Anything a mail provider needs to look up must be DNS-only. The proxy only
# understands HTTP.

locals {
  cm_zone = local.zones["chrismiller.xyz"].id
}

# ---------------------------------------------------------------- MX

resource "cloudflare_dns_record" "mx_primary" {
  zone_id  = local.cm_zone
  name     = "chrismiller.xyz"
  type     = "MX"
  content  = "us1-smtp.messagingengine.com"
  priority = 10
  ttl      = 1
  comment  = "Fastmail primary."
}

resource "cloudflare_dns_record" "mx_secondary" {
  zone_id  = local.cm_zone
  name     = "chrismiller.xyz"
  type     = "MX"
  content  = "us2-smtp.messagingengine.com"
  priority = 20
  ttl      = 1
  comment  = "Fastmail secondary."
}

# ---------------------------------------------------------------- DKIM

# fm1/fm2/fm3._domainkey CNAME fmN.chrismiller.xyz.dkim.fmhosted.com
# MUST be DNS-only (see header).
resource "cloudflare_dns_record" "dkim" {
  for_each = toset(["fm1", "fm2", "fm3"])

  zone_id = local.cm_zone
  name    = "${each.key}._domainkey.chrismiller.xyz"
  type    = "CNAME"
  content = "${each.key}.chrismiller.xyz.dkim.fmhosted.com"
  proxied = false # never true: proxying hides the key from verifiers
  ttl     = 1
  comment = "Fastmail DKIM. Must stay DNS-only."
}

# ---------------------------------------------------------------- SPF / DMARC

resource "cloudflare_dns_record" "spf" {
  zone_id = local.cm_zone
  name    = "chrismiller.xyz"
  type    = "TXT"
  content = "\"v=spf1 include:spf.messagingengine.com -all\""
  ttl     = 1
  comment = "Fastmail SPF. -all: anything else is a forgery."
}

resource "cloudflare_dns_record" "dmarc" {
  zone_id = local.cm_zone
  name    = "_dmarc.chrismiller.xyz"
  type    = "TXT"
  content = "\"v=DMARC1; p=reject; rua=mailto:postmaster@chrismiller.xyz\""
  ttl     = 1
  comment = "p=reject — which is why DKIM being broken actually mattered."
}

# ---------------------------------------------------- domain verification

# Proves domain ownership to Google Search Console, which is what the OAuth
# consent screen checks before it will publish the app out of Testing mode
# (docs/auth.md). A Search Console *Domain* property covers every subdomain,
# so galaxy.chrismiller.xyz is verified by this one record.
resource "cloudflare_dns_record" "google_site_verification" {
  zone_id = local.cm_zone
  name    = "chrismiller.xyz"
  type    = "TXT"
  content = "\"google-site-verification=Ii_XfY8Kuq8YKA1W-HMz_dUWXEyb5MmEfp_wZ7iCRDw\""
  ttl     = 1
  comment = "Google Search Console domain property; gates OAuth consent-screen branding."
}

# -------------------------------------------- werethemille.rs: Resend (send only)
#
# The family tree's sign-in codes, from family@werethemille.rs (docs/gramps.md).
# Resend rather than Fastmail because Fastmail's terms forbid programmatically
# generated mail to outside addresses. Nothing receives mail here: there is no
# MX at the apex, and the codes carry a Reply-To on chrismiller.xyz.
#
# Values are Resend's, from its dashboard for this domain (2026-12-07). The two
# CNAMEs delegate only their own names: each target serves SPF and a bounce MX.

locals {
  wm_zone = local.zones["werethemille.rs"].id
}

resource "cloudflare_dns_record" "wm_resend_dkim" {
  zone_id = local.wm_zone
  name    = "resend._domainkey.werethemille.rs"
  type    = "TXT"
  content = "\"p=MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQDvEZ6YpeJiyR7AUSebE+gkGVlR1IE1us4sfg5FNgdFhHbn74hsobV91ftpaw85JVfUfjPHrXdbqQ9gYOUwb3hj/ErIdv6NbnJgJKouh4GJUrshb+UlhBnKrxIbgNGcFbWvUfII2etj0tu+vZBTyC6bgRvilBbAoWnyAQ1rX3KZGwIDAQAB\""
  ttl     = 1
  comment = "Resend DKIM public key."
}

resource "cloudflare_dns_record" "wm_resend_return_path" {
  for_each = toset(["send", "rsend"])

  zone_id = local.wm_zone
  name    = "${each.key}.werethemille.rs"
  type    = "CNAME"
  content = "${each.key}.forge.rmta.net"
  proxied = false # never true: mail servers read MX and TXT through it
  ttl     = 1
  comment = "Resend SPF and bounces. Must stay DNS-only."
}

resource "cloudflare_dns_record" "wm_dmarc" {
  zone_id = local.wm_zone
  name    = "_dmarc.werethemille.rs"
  type    = "TXT"
  content = "\"v=DMARC1; p=none;\""
  ttl     = 1
  comment = "p=none while Resend sending is new; tighten once codes are landing."
}
