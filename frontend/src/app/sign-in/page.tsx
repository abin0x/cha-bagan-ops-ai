import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";
import { Icon } from "@/components/ui/Icon";
import { SITE } from "@/config/site";
import { SignInForm } from "@/features/django/SignInForm";
import styles from "@/features/django/django.module.css";

export const metadata: Metadata = { title: "Sign in" };

/** Named operator sign-in against the Django backend (accounts come from `manage.py create_operator`). */
export default function SignInPage() {
  return (
    <main className={styles.signin}>
      <div className={styles.signinCard}>
        <span className="row" style={{ gap: 8 }}>
          <Icon name="leaf" size={18} />
          <strong>{SITE.name}</strong>
        </span>
        <h1>Operator sign in</h1>
        <p className="small muted">Use the account your backend administrator created for you.</p>
        <Suspense>
          <SignInForm />
        </Suspense>
        <Link href="/slo" className="small">Continue without signing in</Link>
      </div>
    </main>
  );
}
