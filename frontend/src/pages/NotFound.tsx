import { Link } from "react-router-dom";
import { Compass } from "lucide-react";
import { Button, EmptyState } from "../components/ui";

export default function NotFound() {
  return (
    <div className="py-16">
      <div className="eyebrow mb-3 text-center">404 / route missing</div>
      <EmptyState icon={<Compass size={16} />} title="This page does not exist"
        hint="The destination may have moved, or the link is stale."
        action={<Button asChild variant="solid"><Link to="/">Back to overview</Link></Button>} />
    </div>
  );
}
