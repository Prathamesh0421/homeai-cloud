/** Address search in the house form: look an address up with OpenStreetMap Nominatim and pick one
 * of the matches to drop the house pin there. Searches only on the button or Enter (Nominatim's
 * usage policy forbids search-as-you-type). */

import { useState } from "react";
import { searchAddress, type PlaceMatch } from "../../../api/c1";
import { Button, Field } from "../../../shared";
import { inputClass } from "../components";

export interface AddressSearchProps {
  /** The form's Address box: the search text until the user types their own. */
  address: string;
  onPick: (place: PlaceMatch) => void;
}

const MIN_QUERY = 3;

export function AddressSearch({ address, onPick }: AddressSearchProps) {
  const [typed, setTyped] = useState<string | null>(null);
  const [matches, setMatches] = useState<PlaceMatch[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const query = typed ?? address;

  async function search() {
    const q = query.trim();
    if (q.length < MIN_QUERY) {
      setMessage(`Type at least ${MIN_QUERY} characters of the address.`);
      return;
    }
    setSearching(true);
    setMessage(null);
    setMatches(null);
    setPicked(null);
    try {
      const found = await searchAddress(q);
      setMatches(found);
      if (found.length === 0) setMessage(`No places found for “${q}”. Try just the street and city, or a nearby landmark.`);
    } catch {
      setMessage("Address search is unavailable right now. Type the coordinates or click the map instead.");
    } finally {
      setSearching(false);
    }
  }

  function pick(place: PlaceMatch) {
    onPick(place);
    setMatches(null);
    setPicked(place.label);
  }

  return (
    <div className="space-y-2">
      <div className="flex items-end gap-2">
        <div className="flex-1">
          <Field label="Search address" name="house-address-search">
            <input
              id="house-address-search"
              type="search"
              className={inputClass}
              value={query}
              maxLength={200}
              placeholder="e.g. 200 East Santa Clara Street, San Jose"
              onChange={(e) => setTyped(e.target.value)}
              onKeyDown={(e) => {
                // Enter would otherwise submit the whole house form.
                if (e.key === "Enter") {
                  e.preventDefault();
                  void search();
                }
              }}
            />
          </Field>
        </div>
        <div className="pb-0.5">
          <Button variant="secondary" onClick={() => void search()} disabled={searching}>
            {searching ? "Searching…" : "Find on map"}
          </Button>
        </div>
      </div>
      {message && (
        <p role="alert" className="text-xs text-danger">
          {message}
        </p>
      )}
      {matches && matches.length > 0 && (
        <ul aria-label="Address matches" className="divide-y divide-border overflow-hidden rounded-md border border-border">
          {matches.map((m, i) => (
            <li key={`${i}-${m.latitude},${m.longitude}`}>
              <button
                type="button"
                className="w-full px-3 py-2 text-left text-sm text-ink hover:bg-surface-2 focus:bg-surface-2 focus:outline-none"
                onClick={() => pick(m)}
              >
                {m.label}
              </button>
            </li>
          ))}
        </ul>
      )}
      {picked && (
        <p role="status" className="text-xs text-muted">
          Pinned: {picked}
        </p>
      )}
      <p className="text-[11px] text-muted">Address search by OpenStreetMap Nominatim · © OpenStreetMap contributors</p>
    </div>
  );
}
