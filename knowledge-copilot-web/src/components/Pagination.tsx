/**
 * 分页器：直接对应后端的 skip/limit/total 信封（schemas.Page）。
 * 后端 limit 范围 1~100，默认 20。
 */

export function Pagination({
  skip,
  limit,
  total,
  onChange,
}: {
  skip: number;
  limit: number;
  total: number;
  onChange: (skip: number) => void;
}) {
  if (total === 0) return null;

  const page = Math.floor(skip / limit) + 1;
  const totalPages = Math.max(1, Math.ceil(total / limit));
  const from = total === 0 ? 0 : skip + 1;
  const to = Math.min(skip + limit, total);

  return (
    <div className="pagination">
      <span className="muted text-sm">
        {from}–{to} / 共 {total} 条
      </span>
      <div>
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          disabled={skip <= 0}
          onClick={() => onChange(Math.max(0, skip - limit))}
        >
          上一页
        </button>
        <span className="pagination-page">
          {page} / {totalPages}
        </span>
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          disabled={to >= total}
          onClick={() => onChange(skip + limit)}
        >
          下一页
        </button>
      </div>
    </div>
  );
}
