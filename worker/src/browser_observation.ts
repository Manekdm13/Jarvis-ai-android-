/** Safe, value-free browser observations for JARVIS's staged UI executor. */
export type BrowserFieldObservation = {
  tag: "input" | "textarea" | "select";
  type: string;
  name: string;
  label: string;
  required: boolean;
  disabled: boolean;
  options: string[];
};

export type BrowserButtonObservation = {
  text: string;
  type: string;
  disabled: boolean;
};

export type BrowserFormObservation = {
  action: string;
  method: "get" | "post";
  fields: BrowserFieldObservation[];
  buttons: BrowserButtonObservation[];
};

export type BrowserObservation = {
  title: string;
  text: string;
  forms: BrowserFormObservation[];
};

function boundedText(value: unknown, max: number): string {
  return typeof value === "string" ? value.replace(/\s+/g, " ").trim().slice(0, max) : "";
}

/**
 * Accept only the observation fields explicitly needed for planning.
 * In particular, never forward DOM input values, cookies, storage, or secrets.
 */
export function sanitizeBrowserObservation(value: unknown): BrowserObservation {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return { title: "", text: "", forms: [] };
  }
  const source = value as Record<string, unknown>;
  const rawForms = Array.isArray(source.forms) ? source.forms.slice(0, 20) : [];
  const forms: BrowserFormObservation[] = [];
  for (const raw of rawForms) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) continue;
    const form = raw as Record<string, unknown>;
    const method = boundedText(form.method, 8).toLowerCase() === "post" ? "post" : "get";
    let action = "";
    try {
      const parsed = new URL(typeof form.action === "string" && form.action ? form.action : "");
      if (parsed.protocol === "https:" || parsed.protocol === "http:") {
        action = parsed.origin + parsed.pathname;
      }
    } catch { /* An invalid action is not exposed. */ }
    const fields: BrowserFieldObservation[] = [];
    for (const rawField of (Array.isArray(form.fields) ? form.fields.slice(0, 40) : [])) {
      if (!rawField || typeof rawField !== "object" || Array.isArray(rawField)) continue;
      const field = rawField as Record<string, unknown>;
      const tag = field.tag;
      if (tag !== "input" && tag !== "textarea" && tag !== "select") continue;
      const type = boundedText(field.type, 32).toLowerCase();
      if (tag === "input" && ["password", "hidden", "file", "submit", "button", "image"].includes(type)) continue;
      fields.push({
        tag,
        type,
        name: boundedText(field.name, 80),
        label: boundedText(field.label, 160),
        required: field.required === true,
        disabled: field.disabled === true,
        options: (Array.isArray(field.options) ? field.options : [])
          .slice(0, 30).map(option => boundedText(option, 100)).filter(Boolean),
      });
    }
    const buttons: BrowserButtonObservation[] = [];
    for (const rawButton of (Array.isArray(form.buttons) ? form.buttons.slice(0, 20) : [])) {
      if (!rawButton || typeof rawButton !== "object" || Array.isArray(rawButton)) continue;
      const button = rawButton as Record<string, unknown>;
      buttons.push({
        text: boundedText(button.text, 120),
        type: boundedText(button.type, 24).toLowerCase(),
        disabled: button.disabled === true,
      });
    }
    forms.push({ action, method, fields, buttons });
  }
  return {
    title: boundedText(source.title, 240),
    text: boundedText(source.text, 14_000),
    forms,
  };
}
