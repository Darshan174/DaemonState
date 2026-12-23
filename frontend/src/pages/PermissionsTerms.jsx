import { Link } from "react-router-dom";

import DaemonStateIcon from "../components/DaemonStateIcon";
import "./LandingReplica.css";
import "./PermissionsTerms.css";


const PUBLIC_GITHUB_REPOSITORY = "https://github.com/Darshan174/DaemonState";
const PUBLIC_LICENSE = `${PUBLIC_GITHUB_REPOSITORY}/blob/main/LICENSE`;


export default function PermissionsTerms() {
  return (
    <div className="dsr-landing dsr-terms">
      <header className="dsr-terms-header">
        <Link to="/app" aria-label="DaemonState home" className="dsr-brand">
          <DaemonStateIcon size={29} />
          <span>DaemonState</span>
        </Link>
        <nav aria-label="Legal navigation" className="dsr-terms-header-nav">
          <Link to="/privacy">Privacy</Link>
          <Link to="/app">Open workspace</Link>
        </nav>
      </header>

      <main>
        <div className="dsr-terms-layout">
          <div className="dsr-terms-hero">
            <p className="dsr-terms-kicker">
              <span aria-hidden="true" />
              OPEN-SOURCE LICENSE
            </p>
            <h1 aria-label="Permissions & terms">
              Permissions
              <span>&amp; terms</span>
            </h1>
            <p className="dsr-terms-version">
              MIT LICENSE (OSI-APPROVED OPEN SOURCE)
            </p>
            <div className="dsr-terms-actions">
              <a
                href={PUBLIC_LICENSE}
                target="_blank"
                rel="noreferrer"
                className="dsr-terms-primary"
              >
                Read MIT license <span aria-hidden="true">↗</span>
              </a>
              <a
                href={PUBLIC_GITHUB_REPOSITORY}
                target="_blank"
                rel="noreferrer"
                className="dsr-terms-secondary"
              >
                View GitHub repository <span aria-hidden="true">↗</span>
              </a>
            </div>
          </div>

          <article>
            <header className="dsr-terms-intro">
              <p>
                DaemonState is open-source software released under the MIT
                License. You may use, copy, modify, merge, publish, distribute,
                sublicense, and sell copies of the software.
              </p>
              <aside>
                This page is a plain-language guide. The published{" "}
                <a
                  href={PUBLIC_LICENSE}
                  target="_blank"
                  rel="noreferrer"
                >
                  MIT License
                </a>{" "}
                in the repository controls.
              </aside>
            </header>

            <section>
              <p className="dsr-terms-section-label">PERMISSIONS</p>
              <h2>What the MIT License permits</h2>
              <ul>
                <li>Personal, academic, internal business, and commercial use.</li>
                <li>Modifying, forking, redistributing, and embedding in other projects.</li>
                <li>Self-hosting locally or across teams with zero licensing fees.</li>
              </ul>
            </section>

            <section>
              <p className="dsr-terms-section-label">CONDITIONS</p>
              <h2>Keep the copyright and license notice</h2>
              <ul>
                <li>
                  Include the copyright notice and MIT permission notice in all
                  copies or substantial portions of the software.
                </li>
              </ul>
            </section>

            <section>
              <p className="dsr-terms-section-label">NO WARRANTY</p>
              <h2>Provided as is</h2>
              <p>
                The software is provided &ldquo;as is&rdquo;, without warranty
                of any kind, express or implied, including but not limited to
                the warranties of merchantability, fitness for a particular
                purpose, and noninfringement.
              </p>
            </section>

            <section>
              <p className="dsr-terms-section-label">OTHER COMPONENTS</p>
              <h2>Third-party terms still apply</h2>
              <p>
                Third-party software and fonts keep their own licenses. Review
                the{" "}
                <a href="/assets/legal/THIRD_PARTY_NOTICES.txt">
                  third-party notices
                </a>{" "}
                before redistributing builds.
              </p>
            </section>

            <section>
              <p className="dsr-terms-section-label">PRIVACY / REPOSITORY</p>
              <h2>Questions or issues?</h2>
              <p>
                Read the <Link to="/privacy">privacy notice</Link> or open an
                issue on GitHub.
              </p>
              <a
                href={PUBLIC_GITHUB_REPOSITORY}
                target="_blank"
                rel="noreferrer"
                className="dsr-terms-contact"
              >
                Open GitHub repository <span aria-hidden="true">↗</span>
              </a>
            </section>
          </article>
        </div>
      </main>

      <footer className="dsr-terms-footer">
        <span>© 2026 DaemonState</span>
        <div>
          <Link to="/privacy">Privacy notice</Link>
          <a href={PUBLIC_GITHUB_REPOSITORY} target="_blank" rel="noreferrer">GitHub</a>
        </div>
      </footer>
    </div>
  );
}
