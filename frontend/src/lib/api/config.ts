import "server-only";

/**
 * Private API origin used by Server Components. In the full topology this is
 * the internal HAProxy address that balances the Django API pool. Browser code
 * never sees it: browsers use relative same-origin /api/… URLs.
 */
export const API_ORIGIN = process.env.CHABAGAN_API_INTERNAL_ORIGIN ?? process.env.CHABAGAN_API_ORIGIN ?? "http://127.0.0.1:8000";

/** Only these cookies are forwarded from the operator's request to the API. */
/**
 * Origin of the Django backend (backend/). In Compose this is HAProxy in front of
 * api1/api2. Defaults to API_ORIGIN, where the dev stub serves the same contract.
 */
export const BACKEND_ORIGIN = process.env.CHABAGAN_BACKEND_ORIGIN ?? API_ORIGIN;

export const FORWARDED_COOKIES = ["cb_session"] as const;

export const READ_TIMEOUT_MS = Number(process.env.CHABAGAN_READ_TIMEOUT_MS ?? 4000);
