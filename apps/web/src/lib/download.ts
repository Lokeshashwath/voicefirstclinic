import { ApiError, authorizedFetch } from "@/lib/api/client";

/** Downloads a protected file (PDF etc.) with the in-memory token and saves it via a temporary link. */
export async function downloadFile(url: string, filename: string): Promise<void> {
  const res = await authorizedFetch(url);
  if (!res.ok) {
    let problem;
    try {
      problem = await res.json();
    } catch {
      problem = { title: "Download failed", status: res.status, code: "error", detail: "Download failed." };
    }
    throw new ApiError(problem);
  }
  const objectUrl = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = objectUrl;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(objectUrl), 10_000);
}
