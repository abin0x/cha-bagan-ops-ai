import "server-only";

/**
 * Private API origin used by Server Components. In the full topology this is
 * the internal HAProxy address that balances the Django API pool. Browser code
 * never sees it: browsers use relative same-origin /api/… URLs.
 */
export const API_ORIGIN = process.env.CHABAGAN_API_INTERNAL_ORIGIN ?? process.env.CHABAGAN_API_ORIGIN ?? "http://127.0.0.1:8000";

/**
 * Origin of the Django backend (backend/). In Compose this is HAProxy in front of
 * api1/api2. Defaults to API_ORIGIN, where the dev stub serves the same contract.
 */
export const BACKEND_ORIGIN = process.env.CHABAGAN_BACKEND_ORIGIN ?? API_ORIGIN;

/**
 * Only these cookies are forwarded from the operator's request to the API. In Django mode the
 * API is the Django backend, and the audit trail, overview and platform health need the
 * operator's own Django session there, exactly as the incident pages do.
 */
export const FORWARDED_COOKIES: readonly string[] =
  process.env.CHABAGAN_API_MODE === "django" ? ["cb_session", "cb_operator_session"] : ["cb_session"];

export const READ_TIMEOUT_MS = Number(process.env.CHABAGAN_READ_TIMEOUT_MS ?? 4000);
