export class WikiApi {
  constructor({ base = "", token = "", fetch = globalThis.fetch.bind(globalThis) } = {}) {
    this.base = base.replace(/\/$/, "");
    this.token = token;
    this.fetch = fetch;
  }

  async request(path, body) {
    const response = await this.fetch(this.base + path, {
      method: body === undefined ? "GET" : "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${this.token}`,
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const answer = await response.json().catch(() => {
      throw new Error("сервер ответил не JSON");
    });
    if (!response.ok || answer.ok === false) {
      throw new Error(answer.error || `HTTP ${response.status}`);
    }
    return answer;
  }

  list({ q = "", status = "", limit = 50, offset = 0 } = {}) {
    const query = new URLSearchParams({ q, status, limit: String(limit), offset: String(offset) });
    return this.request(`/api/wiki/articles?${query}`);
  }

  get(idOrSlug) {
    return this.request(`/api/wiki/articles/${encodeURIComponent(idOrSlug)}`);
  }

  revisions(idOrSlug) {
    return this.request(`/api/wiki/articles/${encodeURIComponent(idOrSlug)}/revisions`);
  }

  create(spec) {
    return this.request("/api/wiki/articles", spec);
  }

  save(idOrSlug, payload) {
    return this.request(`/api/wiki/articles/${encodeURIComponent(idOrSlug)}/save`, payload);
  }

  publish(idOrSlug, expect) {
    return this.request(`/api/wiki/articles/${encodeURIComponent(idOrSlug)}/publish`, { expect });
  }

  delete(idOrSlug, expect) {
    return this.request(`/api/wiki/articles/${encodeURIComponent(idOrSlug)}/delete`, { expect });
  }

  recover(idOrSlug, expect) {
    return this.request(`/api/wiki/articles/${encodeURIComponent(idOrSlug)}/recover`, { expect });
  }

  restore(idOrSlug, revision, expect) {
    return this.request(`/api/wiki/articles/${encodeURIComponent(idOrSlug)}/restore`, { revision, expect });
  }
}
