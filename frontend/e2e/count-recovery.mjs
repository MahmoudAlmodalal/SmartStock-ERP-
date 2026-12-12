// The browser sends a real request to whichever disposable fixture this test uses.
// Drop only the app's acknowledgement after the server has replied successfully.
export async function loseNextCountReply(page) {
  await page.evaluate(() => {
    const fetchNormally = window.fetch.bind(window);
    window.fetch = async (url, options) => {
      const isCount = options?.method === "POST" &&
        new URL(url, window.location.href).pathname.endsWith("smartstock.api.v1.count_stock");
      if (!isCount) return fetchNormally(url, options);
      window.fetch = fetchNormally;
      const response = await fetchNormally(url, options);
      if (response.ok) throw new TypeError("Fixture: acknowledgement lost after count commit");
      return response;
    };
  });
}

export function isCountPost(request) {
  return request.method() === "POST" && new URL(request.url()).pathname.endsWith("smartstock.api.v1.count_stock");
}

export async function countReply(page, selector) {
  const [response] = await Promise.all([
    page.waitForResponse((r) => isCountPost(r.request()), { timeout: 45000 }),
    page.click(selector),
  ]);
  const reply = await response.json();
  if (!response.ok() || !reply.message?.count_id) {
    throw new Error(`Fixture count request failed (HTTP ${response.status()})`);
  }
  return { body: response.request().postDataJSON(), count: reply.message };
}
