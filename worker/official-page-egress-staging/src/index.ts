export default {
  async fetch(): Promise<Response> {
    return new Response("Staging qualification worker is not implemented", { status: 501 });
  },
};
