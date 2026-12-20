import { Link } from "react-router-dom";

export function NotFoundPage() {
  return (
    <div className="mx-auto max-w-md py-16 text-center">
      <h1 className="text-xl font-semibold">Page not found</h1>
      <p className="mt-2 text-sm text-slate-600">The page does not exist, or you do not have access to it.</p>
      <Link to="/" className="mt-4 inline-block text-sm font-medium text-brand-700 underline">
        Go to your home page
      </Link>
    </div>
  );
}
