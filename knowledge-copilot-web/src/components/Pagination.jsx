/**
 * 分页器：直接对应后端的 skip/limit/total 信封（schemas.Page）。
 * 后端 limit 范围 1~100，默认 20。
 *
 * 注意后端用的是「偏移量分页」（skip=跳过多少条），不是前端常见的页码/游标：
 * 页码在本组件里由 skip/limit 现算，翻页时 onChange 把新的 skip 回传给父组件发请求。
 */

export function Pagination({
  skip,
  limit,
  total,
  onChange,
}) {
  // total=0 时父组件通常已渲染 EmptyState，分页器整块不占位
  if (total === 0) return null;

  // 纯展示换算，全部由 props 推导、自身无 state：skip/limit -> 第几页/共几页/区间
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
