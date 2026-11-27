import { Anchor, Button, Group, Loader, Modal, Text } from '@mantine/core';
import { useEffect, useState } from 'react';

import { parseDownloadFilename, saveBlob } from '../../api/download';
import client from '../../api/client';
import { errorMessage } from '../../api/errors';
import { fileLabel, formatBytes } from './shared';

// A file kept in a column: what it is and how big, a way to look at it, and a way to save it. Only PDFs and
// pictures get a viewer (the server decides the type from the file's own bytes); everything else is download-only.
export default function FileValue({ recordId, side, column, info }) {
  const [thumb, setThumb] = useState(null);
  const [viewing, setViewing] = useState(null); // blob URL of what is open in the viewer
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const isImage = info.kind === 'image';
  const isPdf = info.kind === 'pdf';

  const fetchFile = (download) => client.get(`diff-records/${recordId}/file/`, {
    params: { side, column, ...(download ? { download: 1 } : {}) },
    responseType: 'blob',
  });

  // A picture's thumbnail loads by itself (files are fetched one at a time, only when a window is open).
  useEffect(() => {
    if (!isImage) return undefined;
    let url = null;
    let cancelled = false;
    fetchFile(false).then((res) => {
      if (cancelled) return;
      url = window.URL.createObjectURL(new Blob([res.data], { type: info.mime }));
      setThumb(url);
    }).catch((e) => !cancelled && setError(errorMessage(e, 'Could not load the picture.')));
    return () => {
      cancelled = true;
      if (url) window.URL.revokeObjectURL(url);
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [recordId, side, column, isImage, info.sha256]);

  useEffect(() => () => { if (viewing) window.URL.revokeObjectURL(viewing); }, [viewing]);

  const view = async () => {
    setBusy(true);
    setError(null);
    try {
      if (isImage && thumb) {
        setViewing(thumb);
      } else {
        const res = await fetchFile(false);
        setViewing(window.URL.createObjectURL(new Blob([res.data], { type: info.mime })));
      }
    } catch (e) {
      setError(errorMessage(e, 'Could not open the file.'));
    } finally {
      setBusy(false);
    }
  };

  const download = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await fetchFile(true);
      saveBlob(new Blob([res.data], { type: info.mime }), parseDownloadFilename(res.headers['content-disposition']) ?? `${column}.bin`);
    } catch (e) {
      setError(errorMessage(e, 'Could not download the file.'));
    } finally {
      setBusy(false);
    }
  };

  const closeViewer = () => {
    // A picture's thumbnail URL is still in use; only a URL made just for the viewer is released here.
    if (viewing && viewing !== thumb) window.URL.revokeObjectURL(viewing);
    setViewing(null);
  };

  return (
    <div data-file-value={column}>
      {isImage && (
        <div style={{ marginBottom: 6 }}>
          {thumb ? (
            <Anchor component="button" type="button" onClick={view} aria-label={`Enlarge ${column}`}>
              <img
                src={thumb}
                alt={`${column}, ${fileLabel(info)}`}
                style={{ maxWidth: 160, maxHeight: 120, display: 'block', border: '1px solid var(--mantine-color-gray-3)', borderRadius: 4 }}
              />
            </Anchor>
          ) : !error && <Loader size="xs" />}
        </div>
      )}
      <Text size="sm" fw={600}>{fileLabel(info)} · {formatBytes(info.size)}</Text>
      <Text size="xs" c="dimmed" title={info.sha256}>Fingerprint {info.sha256.slice(0, 8)}</Text>
      <Group gap="xs" mt={6}>
        {(isPdf || isImage) && (
          <Button size="compact-xs" variant="light" onClick={view} loading={busy && !viewing}>
            {isPdf ? 'View' : 'Enlarge'}
          </Button>
        )}
        <Button size="compact-xs" variant="default" onClick={download} disabled={busy}>Download</Button>
      </Group>
      {error && <Text size="xs" c="red" mt={4}>{error}</Text>}

      <Modal
        opened={!!viewing}
        onClose={closeViewer}
        title={`${column} (${fileLabel(info)})`}
        size="xl"
        data-file-preview
      >
        {viewing && (isPdf ? (
          <iframe title={`${column} preview`} src={viewing} style={{ width: '100%', height: '75vh', border: 0 }} />
        ) : (
          <img src={viewing} alt={`${column} enlarged`} style={{ maxWidth: '100%', display: 'block', margin: '0 auto' }} />
        ))}
      </Modal>
    </div>
  );
}
