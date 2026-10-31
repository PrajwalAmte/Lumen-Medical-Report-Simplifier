import { Link } from 'react-router-dom';

export const BrandHeader: React.FC<{ tagline?: string }> = ({ tagline }) => (
  <header className="bg-white border-b border-gray-200">
    <div className="max-w-7xl mx-auto px-4 py-6 sm:px-6 lg:px-8 text-center">
      <Link
        to="/"
        className="text-3xl sm:text-4xl font-bold bg-gradient-to-r from-blue-600 to-indigo-600 bg-clip-text text-transparent hover:opacity-80 transition-opacity"
      >
        Lumen
      </Link>
      {tagline && <p className="mt-2 text-lg text-gray-600">{tagline}</p>}
    </div>
  </header>
);
