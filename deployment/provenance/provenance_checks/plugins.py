"""The plugin registry the deployment names. Each plugin has its own module, so an edit
re-runs only the checks that use it."""
from okg.substrate.concord.packs.compile import CheckPlugin

from .artist_seen import artist_seen
from .card_found import card_found
from .dealer_named import dealer_named
from .holders import holders
from .ledger_dates import ledger_dates
from .ledger_price import ledger_price
from .loss_list_match import loss_list_match
from .mnr_number import mnr_number
from .object_kind import object_kind
from .size_fit import size_fit
from .war_gap import war_gap

_DETAIL = ()
PLUGINS = {
    "card_found": CheckPlugin("card_found", "2", "decider", card_found,
                              {"card": ("found", "in_a_range"), "detail": _DETAIL},
                              no_result="no card read for this number"),
    "object_kind": CheckPlugin("object_kind", "4", "decider", object_kind,
                               {"kind_fit": ("fits", "differs"), "detail": _DETAIL},
                               no_result="no kind on the item or its own cards"),
    "size_fit": CheckPlugin("size_fit", "6", "decider", size_fit,
                            {"size_fit": ("fits", "differs", "refused"), "detail": _DETAIL},
                            ("tolerance_cm", "tolerance_share"),
                            no_result="no size on the item or its own cards"),
    "artist_seen": CheckPlugin("artist_seen", "4", "decider", artist_seen,
                               {"artist": ("seen", "absent"), "detail": _DETAIL}, ("min_ratio",),
                               no_result="no named artist or no card text"),
    "war_gap": CheckPlugin("war_gap", "8", "decider", war_gap,
                           {"war_gap": ("open", "spanned", "out_of_scope", "undated", "held_over", "unread", "seized",
                                        "no_prewar_record"), "detail": _DETAIL},
                           ("first_year", "last_year", "max_break")),
    "holders": CheckPlugin("holders", "1", "decider", holders,
                           {"holders": ("overlap", "clear"), "detail": _DETAIL}, ("min_years",)),
    "ledger_dates": CheckPlugin("ledger_dates", "3", "decider", ledger_dates,
                                {"dates": ("inside", "outside"), "detail": _DETAIL},
                                ("slack_years",), no_result="no dated dealer step or ledger date"),
    "ledger_price": CheckPlugin("ledger_price", "2", "decider", ledger_price,
                                {"price": ("fits", "differs"), "detail": _DETAIL}, ("max_ratio",),
                                no_result="no dollar price on both sides"),
    "mnr_number": CheckPlugin("mnr_number", "1", "decider", mnr_number,
                              {"number": ("agrees", "disagrees", "several"), "detail": _DETAIL},
                              no_result="no number on one side, or the number read is not tied to the depot"),
    "dealer_named": CheckPlugin("dealer_named", "2", "decider", dealer_named,
                                {"dealer": ("named", "not_named"), "detail": _DETAIL},
                                no_result="no ownership text to read"),
    "loss_list_match": CheckPlugin("loss_list_match", "1", "decider", loss_list_match,
                                   {"loss": ("possible_match", "no_match"), "detail": _DETAIL},
                                   no_result="no named artist or no title words"),
}
