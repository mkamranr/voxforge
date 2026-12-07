import { useTranslation } from "react-i18next";
import { NavLink, Outlet } from "react-router";

import { BackendStatus } from "@/components/BackendStatus";
import { useBackendHealth } from "@/hooks/useBackendHealth";
import { useShellStartup } from "@/hooks/useShellStartup";
import { cx } from "@/ui/cx";
import { Logo } from "@/ui/Logo";

import styles from "./AppShell.module.css";
import { LocaleSwitcher } from "./LocaleSwitcher";
import { SECTIONS } from "./navigation";
import { ThemeToggle } from "./ThemeToggle";

const MAIN_ID = "main-content";

export function AppShell(): React.JSX.Element {
  const { t } = useTranslation();
  const { health, refresh } = useBackendHealth();
  const startup = useShellStartup(health.state === "unreachable");

  return (
    <div className={styles.shell}>
      {/*
        First focusable element in the document. A keyboard user landing on a
        page should not have to tab through the whole navigation rail to reach
        the content, and this is the standard escape (WCAG 2.4.1).
      */}
      <a href={`#${MAIN_ID}`} className={styles.skipLink}>
        {t("nav.skipToContent")}
      </a>

      <header className={styles.header}>
        <span className={styles.brand}>
          <Logo size={28} className={styles.logo} />
          {t("app.name")}
        </span>
        <span className={styles.tagline}>{t("app.tagline")}</span>
        <div className={styles.headerControls}>
          <ThemeToggle />
          <LocaleSwitcher />
        </div>
      </header>

      <div className={styles.body}>
        <nav aria-label={t("nav.primary")} className={styles.nav}>
          <ul className={styles.navList}>
            {SECTIONS.map((section) => (
              <li key={section.id}>
                <NavLink
                  to={section.path}
                  className={({ isActive }) => cx(styles.navLink, isActive && styles.active)}
                >
                  {t(`nav.${section.labelKey}` as "nav.voices")}
                </NavLink>
              </li>
            ))}
          </ul>

          <div className={styles.navFooter}>
            <BackendStatus health={health} onRetry={refresh} startup={startup} />
          </div>
        </nav>

        {/*
          tabIndex={-1} so the skip link can move focus here. Without it the
          browser scrolls to the anchor but leaves focus behind, and the next
          Tab press continues from the navigation -- which is the bug that makes
          most skip links useless.
        */}
        <main id={MAIN_ID} tabIndex={-1} className={styles.main}>
          <Outlet />
        </main>
      </div>
    </div>
  );
}
