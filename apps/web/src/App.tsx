import { RouterProvider } from "react-router";

import { router } from "@/app/routes";

export function App(): React.JSX.Element {
  return <RouterProvider router={router} />;
}
