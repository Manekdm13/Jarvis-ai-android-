/**
 * Node-only test adapter for Cloudflare's Workers runtime module.
 * It supplies the base class symbol so unit tests can import the Worker entrypoint.
 * It does not emulate Cloudflare runtime behavior or mark workflow integration as passed.
 */
export async function resolve(specifier, context, nextResolve) {
  if (specifier === "cloudflare:workers") {
    return {
      url: "data:text/javascript,export%20class%20WorkflowEntrypoint%20%7B%20constructor(env%2C%20ctx)%20%7B%20this.env%20%3D%20env%3B%20this.ctx%20%3D%20ctx%3B%20%7D%20%7D",
      shortCircuit: true
    };
  }
  return nextResolve(specifier, context);
}
