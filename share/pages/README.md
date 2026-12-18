# Public address
Deploy from this directory: `npx wrangler pages deploy public --project-name geostudio-share --branch main`.
The Pages function forwards public GET routes and the same-origin JSON POST for `/api/public/<id>/notes` and private thread routes with their scoped thread key to the existing Worker. Owner operations and Firebase tokens stay on the original Worker. Verify /health, /s/<id>, /api/public/<id>, /viewer.js and /viewer.css before releasing the desktop URL change. Existing Worker links remain valid.
