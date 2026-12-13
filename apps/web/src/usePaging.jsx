import React, { useState } from "react";

export const PAGE_SIZE = 50;

// Long lists show one page at a time, so hundreds of rows are not all drawn at once.
export default function usePaging(children) {
  const rows = React.Children.toArray(children).filter(Boolean);
  const [wanted, setPage] = useState(0);
  const pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  const page = Math.min(wanted, pages - 1);  // a search can shrink the list under the current page
  const pager = pages > 1 && (
    <nav className="pager" aria-label="Pages">
      <button type="button" className="ops-button" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
      <span className="ops-muted">{page * PAGE_SIZE + 1}–{Math.min((page + 1) * PAGE_SIZE, rows.length)} of {rows.length}</span>
      <button type="button" className="ops-button" disabled={page >= pages - 1} onClick={() => setPage(page + 1)}>Next</button>
    </nav>
  );
  return [rows.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE), pager];
}
