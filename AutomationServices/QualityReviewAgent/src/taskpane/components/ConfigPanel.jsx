import { useRef, useState } from "react";

const ConfigPanel = ({ files, disabled, onUpload, onDelete, onClearAll, authenticated, selectedNames = [], onSelect }) => {
  const [expanded, setExpanded] = useState(true);
  const inputRef = useRef(null);
  const folderRef = useRef(null);

  const handlePick = () => {
    if (!disabled) inputRef.current?.click();
  };

  const handleChange = (event) => {
    onUpload(event.target.files);
    // Reset so re-picking the same file still fires a change event.
    event.target.value = "";
  };

  return (
    <div id="config">
      <button type="button"
        className="config-header"
        onClick={() => setExpanded(!expanded)}
        aria-expanded={expanded}
      >
        <span className="config-toggle">{expanded ? "▾" : "▸"}</span>
        <span className="config-title">Source TFLs</span>
        <span className="config-count">{files.length}</span>
      </button>
      {expanded && (
        <div className="config-fields">
          <div className="config-field">
            <div className="source-actions">
              <button className="pick-dir-btn" onClick={handlePick} disabled={disabled}>Upload PDFs</button>
              <button className="pick-dir-btn" onClick={() => folderRef.current?.click()} disabled={disabled}>Upload TFL folder</button>
            </div>
            <input
              ref={inputRef}
              type="file"
              accept=".pdf"
              multiple
              hidden
              disabled={disabled}
              onChange={handleChange}
            />
            <input ref={folderRef} type="file" webkitdirectory="" multiple hidden disabled={disabled} onChange={handleChange} />
            {!authenticated ? (
              <span className="config-hint">Sign in to see your uploaded source files.</span>
            ) : files.length === 0 ? (
              <span className="config-hint">
                No source PDFs uploaded.
              </span>
            ) : (
              <ul className="source-file-list">
                {files.map((file) => (
                  <li key={file.name}>
                    {onSelect && <input type="checkbox" checked={selectedNames.includes(file.name)} disabled={disabled}
                      aria-label={`Include ${file.name} in the next review`} onChange={(event) => onSelect(file.name, event.target.checked)} />}
                    <span className="source-file-name" title={file.name}>
                      {file.name}
                    </span>
                    <button
                      className="source-file-remove"
                      onClick={() => onDelete(file.name)}
                      disabled={disabled}
                      title={`Remove ${file.name}`}
                    >
                      ×
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {files.length > 0 && (
              <button className="clear-sources-btn" onClick={onClearAll} disabled={disabled}>
                Clear all
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
};

export default ConfigPanel;
