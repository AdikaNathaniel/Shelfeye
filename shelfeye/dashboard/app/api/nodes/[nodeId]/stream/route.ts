// Relays a camera's live view from the ShelfEye server. This route replaces
// the generic /api rewrite for streams, which would cut them off after 30 s.

const apiUrl = process.env.SHELFEYE_API_URL ?? "http://localhost:8000";

export const dynamic = "force-dynamic";

export async function GET(request: Request, { params }: { params: Promise<{ nodeId: string }> }) {
  const { nodeId } = await params;
  const path = `/api/nodes/${encodeURIComponent(nodeId)}/stream`;
  const events = new URL(request.url).searchParams.get("format") === "events";
  const cacheControl = "private, no-store, no-transform";
  let upstream: Response;
  try {
    upstream = await fetch(`${apiUrl}${path}${events ? "?format=events" : ""}`, {
      cache: "no-store",
      redirect: "error",
      headers: { cookie: request.headers.get("cookie") ?? "" }, // the server checks the login session
      signal: request.signal, // closing the live view tells the server, which tells the Pi to stop
    });
  } catch {
    return new Response("ShelfEye server unreachable", {
      status: 502,
      headers: { "Cache-Control": cacheControl },
    });
  }
  if (!upstream.ok || !upstream.body) {
    return new Response(upstream.status === 403 ? "Video access denied" : "Live view unavailable", {
      status: upstream.status,
      headers: { "Cache-Control": cacheControl },
    });
  }
  return new Response(upstream.body, {
    headers: {
      "Content-Type": upstream.headers.get("Content-Type") ?? "multipart/x-mixed-replace; boundary=FRAME",
      "Cache-Control": cacheControl,
      "X-Accel-Buffering": "no",
    },
  });
}
