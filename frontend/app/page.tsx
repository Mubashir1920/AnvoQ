import { redirect } from "next/navigation";

// proxy.ts handles "/" in the normal flow (redirects to /orgs or /login
// based on the auth cookie) before this ever renders; this is the fallback.
export default function Home() {
  redirect("/login");
}
