/**
 * Unified Verso SPA root.
 * Routes every Verso page inside one coherent archival workbench layout with
 * instant client-side navigation (zero full-page reloads) and a shared Research
 * Case drawer.
 */
import { useEffect, useState } from "react";
import { ComparePage } from "./find/ComparePage";
import { FindPage } from "./find/FindPage";
import { RecordPage } from "./find/RecordPage";
import { OcrQueuePage } from "./find/OcrQueuePage";
import { ReviewPage } from "./find/ReviewPage";
import { AskPage } from "./find/AskPage";
import { NetworkPage } from "./find/NetworkPage";
import { ActorPage } from "./find/ActorPage";
import { CollectionPage, CollectionsPage } from "./find/CollectionsPage";
import { SalePage, SalesPage } from "./find/SalesPage";
import { EntityPage } from "./find/EntityPage";
import { BriefPage } from "./find/BriefPage";
import { FrameworksPage } from "./find/FrameworksPage";
import { AuthModal } from "./find/AuthModal";
import { CaseDrawer } from "./find/CaseDrawer";
import { fileId } from "./find/recordModel";
import { PlacePage as PvPlacePage, PlacesPage as PvPlacesPage, SourcesPage as PvSourcesPage, StartPage as PvStartPage } from "./find/Pages";
import { actorId, briefSlug, collectionId, entityParams, legacyWorkId, MAP_VIEW, pageOf, placeId, saleId } from "./find/placesModel";
import { installLinkInterceptor, NAV_EVENT, navigateTo } from "./find/router";

export function ProvenanceAtlas() {
  const [loc, setLoc] = useState(() => ({ path: location.pathname, search: location.search }));

  useEffect(() => {
    const sync = () => setLoc({ path: location.pathname, search: location.search });
    window.addEventListener("popstate", sync);
    window.addEventListener(NAV_EVENT, sync);
    const uninstall = installLinkInterceptor();
    return () => {
      window.removeEventListener("popstate", sync);
      window.removeEventListener(NAV_EVENT, sync);
      uninstall();
    };
  }, []);

  const page = pageOf(loc.path);

  // Legacy /provenance/map redirect cleanly into unified Find map view without reload
  useEffect(() => {
    if (page === "map") {
      navigateTo(MAP_VIEW, { replace: true });
    }
  }, [page]);

  const file = fileId(loc.path) || legacyWorkId(loc.path);
  const place = placeId(loc.path);
  const actor = actorId(loc.path);
  const collection = collectionId(loc.path);
  const sale = saleId(loc.path);
  const entity = entityParams(loc.path);
  const brief = briefSlug(loc.path);

  let view;
  switch (page) {
    case "find":
      view = <FindPage key="find" />;
      break;
    case "map":
      view = <FindPage key="find-map" />;
      break;
    case "compare":
      view = <ComparePage key="compare" />;
      break;
    case "file":
      view = <RecordPage key={file} id={file} />;
      break;
    case "review":
      view = <ReviewPage key="review" />;
      break;
    case "ask":
      view = <AskPage key="ask" />;
      break;
    case "network":
      view = <NetworkPage key="network" />;
      break;
    case "places":
      view = <PvPlacesPage key="places" />;
      break;
    case "place":
      view = <PvPlacePage key={place} id={place} />;
      break;
    case "collections":
      view = <CollectionsPage key="collections" />;
      break;
    case "collection":
      view = <CollectionPage key={collection} slug={collection} />;
      break;
    case "sales":
      view = <SalesPage key="sales" />;
      break;
    case "sale":
      view = <SalePage key={sale} slug={sale} />;
      break;
    case "entity":
      view = entity ? <EntityPage key={`${entity.type}:${entity.id}`} type={entity.type} slug={entity.id} /> : <PvStartPage key="start" />;
      break;
    case "actor":
      view = <ActorPage key={actor} id={actor} />;
      break;
    case "brief":
      view = <BriefPage key={brief} slug={brief} />;
      break;
    case "sources":
      view = <PvSourcesPage key="sources" />;
      break;
    case "ocr-queue":
      view = <OcrQueuePage key="ocr-queue" />;
      break;
    case "frameworks":
      view = <FrameworksPage key="frameworks" />;
      break;
    case "start":
    default:
      view = <PvStartPage key="start" />;
      break;
  }

  return (
    <>
      {view}
      <CaseDrawer />
      <AuthModal />
    </>
  );
}
