export function isFixturePost(request, method) {
  return request.method() === "POST" && new URL(request.url()).pathname.endsWith("smartstock.api.v1." + method);
}
export const isCountPost = (request) => isFixturePost(request, "count_stock");

// Read one fixture acknowledgement inside the browser before optionally hiding
// it from the app. Each wait has a deadline, even when a response never arrives.
export async function fixturePostReply(page, method, click, { loseReply = false, failNextRead = "" } = {}) {
  await page.evaluate(({ method, lose, nextRead }) => {
    const fetchNormally = window.fetch.bind(window);
    delete window.__fixturePostReply;
    window.fetch = async (url, options) => {
      const target = new URL(url, window.location.href).pathname;
      if (options?.method !== "POST" || !target.endsWith("smartstock.api.v1." + method)) {
        return fetchNormally(url, options);
      }
      window.fetch = fetchNormally;
      try {
        const response = await fetchNormally(url, options);
        const reply = await response.clone().json();
        window.__fixturePostReply = {
          status: response.status, body: JSON.parse(options.body), data: reply.message, code: reply.error?.code,
        };
        if (lose && response.ok) throw new TypeError("Fixture: acknowledgement lost after commit");
        if (nextRead && response.ok) {
          // Arm the failure only once this write is acknowledged. An unrelated list
          // request from an earlier action must not consume the failure.
          window.fetch = async (readUrl, readOptions) => {
            const readTarget = new URL(readUrl, window.location.href).pathname;
            if ((readOptions?.method ?? "GET") === "GET" && readTarget.endsWith("smartstock.api.v1." + nextRead)) {
              window.fetch = fetchNormally;
              throw new TypeError("Fixture: follow-up read failed after commit");
            }
            return fetchNormally(readUrl, readOptions);
          };
        }
        return response;
      } catch (error) {
        window.__fixturePostReply ??= { failure: String(error) };
        throw error;
      }
    };
  }, { method, lose: loseReply, nextRead: failNextRead });
  await click();
  const handle = await page.waitForFunction(() => window.__fixturePostReply, null, { timeout: 45000 });
  const reply = await handle.jsonValue();
  if (!reply.data || reply.status < 200 || reply.status >= 300) {
    throw Object.assign(new Error(`Fixture ${method} request failed: ${reply.failure ?? "HTTP " + reply.status}`),
      { status: reply.status, code: reply.code });
  }
  return { body: reply.body, data: reply.data };
}

export async function countReply(page, selector, options) {
  const reply = await fixturePostReply(page, "count_stock", () => page.click(selector, { timeout: 30000 }), options);
  if (!reply.data.count_id) throw new Error("Fixture count did not return a count ID");
  return { body: reply.body, count: reply.data };
}
