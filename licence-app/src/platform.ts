/** The few things that differ between the Windows app (Tauri), the Android app (Capacitor) and a plain browser. */
import { Clipboard } from "@capacitor/clipboard";
import { Capacitor } from "@capacitor/core";
import { Share } from "@capacitor/share";

export const isNative = Capacitor.isNativePlatform();
export const isTauri = "__TAURI_INTERNALS__" in window;

export async function copy(text: string): Promise<void> {
  if (isNative) await Clipboard.write({ string: text });
  else await navigator.clipboard.writeText(text);
}

/** The text on the clipboard, or null when the system does not hand it over (then the user pastes by hand). */
export async function paste(): Promise<string | null> {
  try {
    if (isNative) return (await Clipboard.read()).value ?? null;
    return await navigator.clipboard.readText();
  } catch { return null; }
}

/** Hand a text to another app (Android), or write it to a file (Windows, browser). Returns where it went, if known. */
export async function sendOut(name: string, text: string, title: string): Promise<string | null> {
  if (isNative) {
    await Share.share({ title, text, dialogTitle: title });
    return null;
  }
  if (isTauri) {
    const { invoke } = await import("@tauri-apps/api/core");
    return await invoke<string>("save_text", { name, text });
  }
  const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
  return null;
}
