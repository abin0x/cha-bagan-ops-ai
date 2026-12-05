// Random synthetic payments. Every call draws fresh values from a crypto source, so no two
// requests share a payment id, idempotency key, customer or trace, and amounts follow a
// long-tailed spread like real checkout traffic. Nothing here is a real card or account.

import { randomBytes, randomInt, randomUUID } from "node:crypto";

const pick = (list) => list[randomInt(list.length)];
const weighted = (pairs) => {
  const total = pairs.reduce((n, [, w]) => n + w, 0);
  let r = randomInt(total);
  for (const [value, w] of pairs) if ((r -= w) < 0) return value;
  return pairs[0][0];
};

const MERCHANT_KIND = ["Grocery", "Pharmacy", "Electronics", "Fashion", "Restaurant", "Travel", "Utilities", "Books", "Telecom", "Education", "Ride", "Hotel"];
const MERCHANT_NAME = ["Meghna", "Padma", "Karnaphuli", "Sundarban", "Jamuna", "Surma", "Teesta", "Rupsha", "Shitalakshya", "Madhumati", "Gorai", "Buriganga", "Kushiyara", "Dhaleshwari", "Arial Khan", "Atrai"];
const CITY = [["Dhaka", 34], ["Chattogram", 16], ["Sylhet", 8], ["Khulna", 8], ["Rajshahi", 7], ["Barishal", 5], ["Rangpur", 6], ["Mymensingh", 6], ["Cumilla", 6], ["Gazipur", 9], ["Narayanganj", 7], ["Bogura", 4]];
const METHOD = [["card", 38], ["mobile_wallet", 41], ["bank_transfer", 12], ["qr", 9]];
const CARD = [["visa", 52], ["mastercard", 38], ["amex", 6], ["unionpay", 4]];
const WALLET = [["bkash", 55], ["nagad", 30], ["rocket", 10], ["upay", 5]];
const CHANNEL = [["app", 58], ["web", 31], ["pos", 11]];
const DEVICE = { app: ["android", "android", "ios"], web: ["web-chrome", "web-chrome", "web-safari", "web-firefox", "web-edge"], pos: ["pos-terminal", "softpos-android"] };

/** Long-tailed amount in BDT: many small baskets, a few large orders. */
function amount() {
  const u = (randomInt(1, 1_000_000) / 1_000_000);
  const v = (randomInt(1, 1_000_000) / 1_000_000);
  const normal = Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v);
  const bdt = Math.exp(6.6 + 1.05 * normal); // median ≈ 735 BDT
  return Math.min(250_000, Math.max(20, Math.round(bdt * 100) / 100));
}

export function randomPayment() {
  const method = weighted(METHOD);
  const kind = pick(MERCHANT_KIND);
  const channel = weighted(CHANNEL);
  const instrument =
    method === "card" ? { network: weighted(CARD), last4: String(randomInt(10_000)).padStart(4, "0") }
    : method === "mobile_wallet" ? { wallet: weighted(WALLET), account: `01${randomInt(3, 10)}••••${String(randomInt(10_000)).padStart(4, "0")}` }
    : method === "bank_transfer" ? { bank_ref: `BT${randomBytes(4).toString("hex").toUpperCase()}` }
    : { qr_ref: `QR${randomBytes(3).toString("hex").toUpperCase()}` };
  return {
    idempotency_key: randomUUID(),
    customer: `cus_${randomBytes(5).toString("hex")}`,
    merchant: { id: `mer_${randomBytes(3).toString("hex")}`, name: `${pick(MERCHANT_NAME)} ${kind}`, category: kind.toLowerCase() },
    amount: amount(),
    currency: "BDT",
    method,
    instrument,
    channel,
    device: pick(DEVICE[channel]),
    city: weighted(CITY),
  };
}

const DECLINE = [["insufficient_funds", 46], ["do_not_honor", 18], ["card_expired", 9], ["risk_blocked", 15], ["limit_exceeded", 12]];

/** Customer-side decline: the platform worked, the issuer or risk check said no. Not an incident. */
export function maybeDecline(payment) {
  const base = payment.amount > 50_000 ? 0.09 : 0.025;
  return Math.random() < base ? weighted(DECLINE) : null;
}
