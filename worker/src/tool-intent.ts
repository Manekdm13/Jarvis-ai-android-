import { executeRegisteredTool } from "./tool-registry.ts";

export interface ChatToolIntentResult {
  tool: string;
  reply: string;
  output: Record<string, unknown>;
}

/** Recognize only explicit, bounded calculator and unit-conversion requests. */
export function executeChatToolIntent(message: string): ChatToolIntentResult | null {
  const text = message.trim();
  const calculation = text.match(/^(?:please\\s+)?(?:calculate|compute|evaluate|what\\s+is|what's)\\s+(.+?)[?.!]*$/i);
  if (calculation) {
    const expression = calculation[1].trim();
    if (/[+*/%^()\\-]/.test(expression) && /^[0-9+*/%().\\s^-]{1,120}$/.test(expression)) {
      const result = executeRegisteredTool("calculator.evaluate", { expression });
      const value = result.output.value;
      return {
        tool: "calculator.evaluate",
        reply: `${expression} = ${String(value)}`,
        output: result.output,
      };
    }
  }

  const conversion = text.match(/^(?:please\\s+)?convert\\s+(-?(?:\\d+(?:\\.\\d*)?|\\.\\d+))\\s*([a-z]+)\\s+(?:to|into)\\s+([a-z]+)[?.!]*$/i);
  if (!conversion) return null;
  const aliases: Record<string, string> = {
    meter: "m", meters: "m", metre: "m", metres: "m",
    kilometer: "km", kilometers: "km", kilometre: "km", kilometres: "km",
    centimeter: "cm", centimeters: "cm", centimetre: "cm", centimetres: "cm",
    millimeter: "mm", millimeters: "mm", millimetre: "mm", millimetres: "mm",
    mile: "mi", miles: "mi", foot: "ft", feet: "ft", inch: "in", inches: "in",
    kilogram: "kg", kilograms: "kg", gram: "g", grams: "g", milligram: "mg", milligrams: "mg",
    pound: "lb", pounds: "lb", ounce: "oz", ounces: "oz",
    liter: "l", liters: "l", litre: "l", litres: "l", milliliter: "ml", milliliters: "ml",
    gallon: "gal", gallons: "gal", second: "s", seconds: "s", minute: "min", minutes: "min",
    hour: "h", hours: "h", celsius: "c", fahrenheit: "f", kelvin: "k",
  };
  const normalize = (unit: string) => aliases[unit.toLowerCase()] || unit.toLowerCase();
  const value = Number(conversion[1]);
  const from = normalize(conversion[2]);
  const to = normalize(conversion[3]);
  const result = executeRegisteredTool("units.convert", { value, from, to });
  return {
    tool: "units.convert",
    reply: `${conversion[1]} ${conversion[2]} = ${String(result.output.value)} ${conversion[3]}`,
    output: result.output,
  };
}
