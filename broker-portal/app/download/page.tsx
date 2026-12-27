'use client';

/**
 * Download Page
 *
 * Public landing page for downloading the Keepr desktop app.
 * Uses server-side /api/download route for reliable redirects.
 */

import { useEffect, useState } from 'react';
import { Download } from 'lucide-react';
import { buttonClasses } from '@keepr/design-system';
import { Wordmark } from '@keepr/ui';
import { detectPlatform, type Platform } from '@/lib/download/platform';
import { MicrosoftStoreBadge } from '@/components/download/MicrosoftStoreBadge';

const DOWNLOADS: Record<string, string> = {
  'mac-arm': 'Download for macOS (Apple Silicon)',
  'mac-intel': 'Download for macOS (Intel)',
  'windows': 'Download for Windows',
};

export default function DownloadPage() {
  const [platform, setPlatform] = useState<Platform>('unknown');
  const [autoStarted, setAutoStarted] = useState(false);

  useEffect(() => {
    const detected = detectPlatform();
    setPlatform(detected);

    // Auto-start download after a short delay
    if (detected !== 'unknown') {
      const timer = setTimeout(() => {
        setAutoStarted(true);
        window.location.href = `/api/download?platform=${detected}`;
      }, 500);
      return () => clearTimeout(timer);
    }
  }, []);

  const primaryLabel = platform !== 'unknown' ? DOWNLOADS[platform] : null;

  return (
    <div className="min-h-screen flex items-center justify-center bg-gray-50 py-12 px-4">
      <div className="max-w-md w-full text-center space-y-6">
        <h1 className="text-3xl font-bold text-gray-900"><Wordmark /></h1>

        <div className="bg-white rounded-lg border border-gray-200 p-8 space-y-5">
          <h2 className="text-xl font-semibold text-gray-900">
            Download Keepr
          </h2>

          {autoStarted ? (
            <p className="text-gray-600">
              Your download should begin automatically.
              If it doesn&apos;t,{' '}
              <a
                href={`/api/download?platform=${platform}`}
                className="text-primary-600 hover:text-primary-700 underline"
              >
                click here
              </a>.
            </p>
          ) : (
            <p className="text-gray-600">
              Get the Keepr desktop app for real estate transaction auditing.
            </p>
          )}

          {/* Primary download button */}
          {primaryLabel && (
            <a
              href={`/api/download?platform=${platform}`}
              className={buttonClasses('primary', 'md', 'w-full')}
            >
              <Download className="h-4 w-4" />
              <span>{primaryLabel}</span>
            </a>
          )}

          {/* BACKLOG-4067: Store badge, outside the autoStarted ternary so it stays after the auto-download starts. */}
          <MicrosoftStoreBadge show={platform === 'windows'} label="Or get it from the Microsoft Store" />

          {/* Other platforms */}
          <div className="pt-2 border-t border-gray-100 space-y-2">
            <p className="text-sm text-gray-500">Other platforms</p>
            {Object.entries(DOWNLOADS)
              .filter(([key]) => key !== platform)
              .map(([key, label]) => (
                <a
                  key={key}
                  href={`/api/download?platform=${key}`}
                  className="block text-sm text-primary-600 hover:text-primary-700"
                >
                  {label}
                </a>
              ))}
          </div>
        </div>
      </div>
    </div>
  );
}
