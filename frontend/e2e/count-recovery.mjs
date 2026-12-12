export function isCountPost(request) {
  return request.method() === "POST" && new URL(request.url()).pathname.endsWith("smartstock.api.v1.count_stock");
}

// Intercept a single fixture call. Read the actual acknowledgement inside the
// browser before optionally hiding it from the app; no unbounded CDP body read.
export async function countReply(page, selector, { loseReply = false } = {}) {
  await page.evaluate((lose) => {
    const fetchNormally = window.fetch.bind(window);
    delete window.__fixtureCountReply;
    window.fetch = async (url, options) => {
      const target = new URL(url, window.location.href).pathname;
      if (options?.method !== "POST" || !target.endsWith("smartstock.api.v1.count_stock")) {
        return fetchNormally(url, options);
      }
      window.fetch = fetchNormally;
      try {
        const response = await fetchNormally(url, options);
        const reply = await response.clone().json();
        window.__fixtureCountReply = {
          status: response.status, body: JSON.parse(options.body), count: reply.message,
        };
        if (lose && response.ok) throw new TypeError("Fixture: acknowledgement lost after count commit");
        return response;
      } catch (error) {
        window.__fixtureCountReply ??= { failure: String(error) };
        throw error;
      }
    };
  }, loseReply);
  await page.click(selector, { timeout: 30000 });
  const handle = await page.waitForFunction(() => window.__fixtureCountReply, null, { timeout: 45000 });
  const reply = await handle.jsonValue();
  if (!reply.count?.count_id || reply.status < 200 || reply.status >= 300) {
    throw new Error(`Fixture count request failed: ${reply.failure ?? "HTTP " + reply.status}`);
  }
  return { body: reply.body, count: reply.count };
}
