/**
 * BACKLOG-4292 decisions page fixtures, TRANSCRIBED from two real runs on the hosted
 * test database, each rolled back or read only:
 *  - every success shape, the stale and missing-revision refusals, the internal-user
 *    refusals, rev_loaded and rev_after_owner_comment: supabase/tests/backlog-4292/
 *    fixture-pages-4292r-post.sql (md5 67bffe0c8fb4be5ed041958157b68df9), run after
 *    migration 20261222120000 was applied; answer 31979 characters, md5 55f30cb3341f551cf3a4ffb87c97aaab.
 *  - only the refusals unchanged since migration 20261222110000 (Other needs a text, Only
 *    Other takes a text, Unknown option, withdrawn, already open, not found, not on the
 *    owner list, internal role required, owner-not-portal) and item_empty:
 *    supabase/tests/backlog-4292/fixture-pages-4292.sql (md5 331276a52088e575ae7f9e2235b64bb5);
 *    answer 26251 characters, md5 e012b5af33a75eb1210eaa3ba4c6fcdf.
 *
 * Keys, shapes, strings, nulls and order are as captured. Only ids are replaced: every
 * real uuid, in either run, maps to one generated id(n), the same real id always to the
 * same n. Not edited by hand; regenerate from the answer files.
 *
 * Shapes no capture contains are at the bottom, each marked DERIVED.
 */

/** Generated stand-in ids (no literal uuid in the repo). */
export const id = (n: number): string => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`;

export const FX = {
  create_ret_agent: {
    "id": id(1),
    "item": {
      "id": id(2),
      "title": "fx4292r page item a",
      "status": "waiting_for_user",
      "legacy_id": null,
      "item_number": 181
    },
    "title": "fx4292r page first",
    "answer": null,
    "status": "open",
    "context": "Line one.",
    "options": [
      {
        "key": "A",
        "label": "First",
        "detail": "one"
      },
      {
        "key": "B",
        "label": "Second"
      },
      {
        "key": "C",
        "label": "Third"
      }
    ],
    "caller_id": null,
    "created_at": "2026-12-22T10:34:17.448815+00:00",
    "updated_at": "2026-12-22T10:34:17.448815+00:00",
    "answer_text": null,
    "answered_at": null,
    "answered_by": null,
    "content_rev": 1,
    "answer_choice": null,
    "answer_source": null,
    "comment_count": 0,
    "created_by_id": null,
    "last_comments": [],
    "created_by_kind": "agent",
    "decision_number": 24,
    "recommended_key": "A",
    "created_by_label": "fx lane",
    "last_activity_at": "2026-12-22T10:34:17.448815+00:00",
    "last_activity_by": "agent",
    "last_activity_kind": "created",
    "answered_content_rev": null,
    "last_owner_activity_at": null
  },
  create_ret_owner: {
    "id": id(3),
    "item": {
      "id": id(4),
      "title": "fx4292r page item b",
      "status": "waiting_for_user",
      "legacy_id": null,
      "item_number": 182
    },
    "title": "fx4292r page by the owner",
    "answer": null,
    "status": "open",
    "context": "",
    "options": [
      {
        "key": "A",
        "label": "First"
      },
      {
        "key": "B",
        "label": "Second"
      }
    ],
    "caller_id": id(5),
    "created_at": "2026-12-22T10:34:17.448815+00:00",
    "updated_at": "2026-12-22T10:34:17.448815+00:00",
    "answer_text": null,
    "answered_at": null,
    "answered_by": null,
    "content_rev": 1,
    "answer_choice": null,
    "answer_source": null,
    "comment_count": 0,
    "created_by_id": id(5),
    "last_comments": [],
    "created_by_kind": "owner",
    "decision_number": 26,
    "recommended_key": null,
    "created_by_label": "Owner",
    "last_activity_at": "2026-12-22T10:34:17.448815+00:00",
    "last_activity_by": "owner",
    "last_activity_kind": "created",
    "answered_content_rev": null,
    "last_owner_activity_at": "2026-12-22T10:34:17.448815+00:00"
  },
  create_ret_internal: {
    "id": id(6),
    "item": {
      "id": id(2),
      "title": "fx4292r page item a",
      "status": "waiting_for_user",
      "legacy_id": null,
      "item_number": 181
    },
    "title": "fx4292r page by an internal user",
    "answer": null,
    "status": "open",
    "context": "",
    "options": [
      {
        "key": "A",
        "label": "First"
      },
      {
        "key": "B",
        "label": "Second"
      }
    ],
    "caller_id": id(7),
    "created_at": "2026-12-22T10:34:17.448815+00:00",
    "updated_at": "2026-12-22T10:34:17.448815+00:00",
    "answer_text": null,
    "answered_at": null,
    "answered_by": null,
    "content_rev": 1,
    "answer_choice": null,
    "answer_source": null,
    "comment_count": 0,
    "created_by_id": null,
    "last_comments": [],
    "created_by_kind": "agent",
    "decision_number": 27,
    "recommended_key": null,
    "created_by_label": "internal user",
    "last_activity_at": "2026-12-22T10:34:17.448815+00:00",
    "last_activity_by": "agent",
    "last_activity_kind": "created",
    "answered_content_rev": null,
    "last_owner_activity_at": null
  },
  comment_ret_agent: {
    "id": id(8),
    "seq": 143,
    "body": "Agent comment.",
    "created_at": "2026-12-22T10:34:17.448815+00:00",
    "author_kind": "agent",
    "decision_id": id(1),
    "author_label": "fx lane"
  },
  comment_ret_owner: {
    "id": id(9),
    "seq": 149,
    "body": "Owner comment.",
    "created_at": "2026-12-22T10:34:17.448815+00:00",
    "author_kind": "owner",
    "decision_id": id(1),
    "author_label": "Owner"
  },
  comment_ret_internal: {
    "id": id(10),
    "seq": 161,
    "body": "Internal user comment.",
    "created_at": "2026-12-22T10:34:17.448815+00:00",
    "author_kind": "agent",
    "decision_id": id(11),
    "author_label": "internal user"
  },
  detail_d1_loaded: {
    "events": [
      {
        "id": id(12),
        "seq": 139,
        "actor_id": null,
        "caller_id": null,
        "new_value": {
          "title": "fx4292r page first",
          "options": [
            {
              "key": "A",
              "label": "First",
              "detail": "one"
            },
            {
              "key": "B",
              "label": "Second"
            },
            {
              "key": "C",
              "label": "Third"
            }
          ],
          "recommended_key": "A"
        },
        "old_value": null,
        "actor_kind": "agent",
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "event_type": "created",
        "actor_label": "fx lane",
        "content_rev": 1
      }
    ],
    "related": [],
    "comments": [
      {
        "id": id(8),
        "seq": 143,
        "body": "Agent comment.",
        "author_id": null,
        "caller_id": null,
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "author_kind": "agent",
        "author_label": "fx lane"
      }
    ],
    "decision": {
      "id": id(1),
      "item": {
        "id": id(2),
        "title": "fx4292r page item a",
        "status": "waiting_for_user",
        "legacy_id": null,
        "item_number": 181
      },
      "title": "fx4292r page first",
      "answer": null,
      "status": "open",
      "context": "Line one.",
      "options": [
        {
          "key": "A",
          "label": "First",
          "detail": "one"
        },
        {
          "key": "B",
          "label": "Second"
        },
        {
          "key": "C",
          "label": "Third"
        }
      ],
      "caller_id": null,
      "created_at": "2026-12-22T10:34:17.448815+00:00",
      "updated_at": "2026-12-22T10:34:17.448815+00:00",
      "answer_text": null,
      "answered_at": null,
      "answered_by": null,
      "content_rev": 1,
      "answer_choice": null,
      "answer_source": null,
      "comment_count": 1,
      "created_by_id": null,
      "last_comments": [
        {
          "id": id(8),
          "seq": 143,
          "body": "Agent comment.",
          "caller_id": null,
          "created_at": "2026-12-22T10:34:17.448815+00:00",
          "author_kind": "agent",
          "author_label": "fx lane"
        }
      ],
      "created_by_kind": "agent",
      "decision_number": 24,
      "recommended_key": "A",
      "created_by_label": "fx lane",
      "last_activity_at": "2026-12-22T10:34:17.448815+00:00",
      "last_activity_by": "agent",
      "last_activity_kind": "comment",
      "answered_content_rev": null,
      "last_owner_activity_at": null
    }
  },
  detail_d1_after_edit_and_comment: {
    "events": [
      {
        "id": id(12),
        "seq": 139,
        "actor_id": null,
        "caller_id": null,
        "new_value": {
          "title": "fx4292r page first",
          "options": [
            {
              "key": "A",
              "label": "First",
              "detail": "one"
            },
            {
              "key": "B",
              "label": "Second"
            },
            {
              "key": "C",
              "label": "Third"
            }
          ],
          "recommended_key": "A"
        },
        "old_value": null,
        "actor_kind": "agent",
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "event_type": "created",
        "actor_label": "fx lane",
        "content_rev": 1
      },
      {
        "id": id(13),
        "seq": 145,
        "actor_id": null,
        "caller_id": null,
        "new_value": {
          "title": "fx4292r page first, edited",
          "context": "Line one.",
          "options": [
            {
              "key": "A",
              "label": "First",
              "detail": "one"
            },
            {
              "key": "B",
              "label": "Second"
            },
            {
              "key": "C",
              "label": "Third"
            }
          ],
          "recommended_key": "A"
        },
        "old_value": {
          "title": "fx4292r page first",
          "context": "Line one.",
          "options": [
            {
              "key": "A",
              "label": "First",
              "detail": "one"
            },
            {
              "key": "B",
              "label": "Second"
            },
            {
              "key": "C",
              "label": "Third"
            }
          ],
          "recommended_key": "A"
        },
        "actor_kind": "agent",
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "event_type": "edited",
        "actor_label": "fx editor",
        "content_rev": 2
      }
    ],
    "related": [],
    "comments": [
      {
        "id": id(8),
        "seq": 143,
        "body": "Agent comment.",
        "author_id": null,
        "caller_id": null,
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "author_kind": "agent",
        "author_label": "fx lane"
      },
      {
        "id": id(14),
        "seq": 147,
        "body": "Agent comment after the edit.",
        "author_id": null,
        "caller_id": null,
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "author_kind": "agent",
        "author_label": "fx lane"
      }
    ],
    "decision": {
      "id": id(1),
      "item": {
        "id": id(2),
        "title": "fx4292r page item a",
        "status": "waiting_for_user",
        "legacy_id": null,
        "item_number": 181
      },
      "title": "fx4292r page first, edited",
      "answer": null,
      "status": "open",
      "context": "Line one.",
      "options": [
        {
          "key": "A",
          "label": "First",
          "detail": "one"
        },
        {
          "key": "B",
          "label": "Second"
        },
        {
          "key": "C",
          "label": "Third"
        }
      ],
      "caller_id": null,
      "created_at": "2026-12-22T10:34:17.448815+00:00",
      "updated_at": "2026-12-22T10:34:17.448815+00:00",
      "answer_text": null,
      "answered_at": null,
      "answered_by": null,
      "content_rev": 2,
      "answer_choice": null,
      "answer_source": null,
      "comment_count": 2,
      "created_by_id": null,
      "last_comments": [
        {
          "id": id(8),
          "seq": 143,
          "body": "Agent comment.",
          "caller_id": null,
          "created_at": "2026-12-22T10:34:17.448815+00:00",
          "author_kind": "agent",
          "author_label": "fx lane"
        },
        {
          "id": id(14),
          "seq": 147,
          "body": "Agent comment after the edit.",
          "caller_id": null,
          "created_at": "2026-12-22T10:34:17.448815+00:00",
          "author_kind": "agent",
          "author_label": "fx lane"
        }
      ],
      "created_by_kind": "agent",
      "decision_number": 24,
      "recommended_key": "A",
      "created_by_label": "fx lane",
      "last_activity_at": "2026-12-22T10:34:17.448815+00:00",
      "last_activity_by": "agent",
      "last_activity_kind": "comment",
      "answered_content_rev": null,
      "last_owner_activity_at": null
    }
  },
  detail_d1: {
    "events": [
      {
        "id": id(12),
        "seq": 139,
        "actor_id": null,
        "caller_id": null,
        "new_value": {
          "title": "fx4292r page first",
          "options": [
            {
              "key": "A",
              "label": "First",
              "detail": "one"
            },
            {
              "key": "B",
              "label": "Second"
            },
            {
              "key": "C",
              "label": "Third"
            }
          ],
          "recommended_key": "A"
        },
        "old_value": null,
        "actor_kind": "agent",
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "event_type": "created",
        "actor_label": "fx lane",
        "content_rev": 1
      },
      {
        "id": id(13),
        "seq": 145,
        "actor_id": null,
        "caller_id": null,
        "new_value": {
          "title": "fx4292r page first, edited",
          "context": "Line one.",
          "options": [
            {
              "key": "A",
              "label": "First",
              "detail": "one"
            },
            {
              "key": "B",
              "label": "Second"
            },
            {
              "key": "C",
              "label": "Third"
            }
          ],
          "recommended_key": "A"
        },
        "old_value": {
          "title": "fx4292r page first",
          "context": "Line one.",
          "options": [
            {
              "key": "A",
              "label": "First",
              "detail": "one"
            },
            {
              "key": "B",
              "label": "Second"
            },
            {
              "key": "C",
              "label": "Third"
            }
          ],
          "recommended_key": "A"
        },
        "actor_kind": "agent",
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "event_type": "edited",
        "actor_label": "fx editor",
        "content_rev": 2
      },
      {
        "id": id(15),
        "seq": 151,
        "actor_id": id(5),
        "caller_id": id(5),
        "new_value": {
          "answer": {
            "text": null,
            "label": "First",
            "choice": "A"
          },
          "status": "answered"
        },
        "old_value": {
          "answer": null,
          "status": "open"
        },
        "actor_kind": "owner",
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "event_type": "answered",
        "actor_label": null,
        "content_rev": 2
      },
      {
        "id": id(16),
        "seq": 153,
        "actor_id": id(5),
        "caller_id": id(5),
        "new_value": {
          "answer": {
            "text": "Free text answer.",
            "label": "Other",
            "choice": "other"
          },
          "status": "answered"
        },
        "old_value": {
          "answer": {
            "text": null,
            "label": "First",
            "choice": "A"
          },
          "status": "answered"
        },
        "actor_kind": "owner",
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "event_type": "answer_changed",
        "actor_label": null,
        "content_rev": 2
      },
      {
        "id": id(17),
        "seq": 155,
        "actor_id": id(5),
        "caller_id": id(5),
        "new_value": {
          "answer": null,
          "status": "open"
        },
        "old_value": {
          "answer": {
            "text": "Free text answer.",
            "label": "Other",
            "choice": "other"
          },
          "status": "answered"
        },
        "actor_kind": "owner",
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "event_type": "reopened",
        "actor_label": null,
        "content_rev": 2
      }
    ],
    "related": [
      {
        "id": id(6),
        "title": "fx4292r page by an internal user",
        "status": "open",
        "decision_number": 27
      }
    ],
    "comments": [
      {
        "id": id(8),
        "seq": 143,
        "body": "Agent comment.",
        "author_id": null,
        "caller_id": null,
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "author_kind": "agent",
        "author_label": "fx lane"
      },
      {
        "id": id(14),
        "seq": 147,
        "body": "Agent comment after the edit.",
        "author_id": null,
        "caller_id": null,
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "author_kind": "agent",
        "author_label": "fx lane"
      },
      {
        "id": id(9),
        "seq": 149,
        "body": "Owner comment.",
        "author_id": id(5),
        "caller_id": id(5),
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "author_kind": "owner",
        "author_label": "Owner"
      }
    ],
    "decision": {
      "id": id(1),
      "item": {
        "id": id(2),
        "title": "fx4292r page item a",
        "status": "waiting_for_user",
        "legacy_id": null,
        "item_number": 181
      },
      "title": "fx4292r page first, edited",
      "answer": null,
      "status": "open",
      "context": "Line one.",
      "options": [
        {
          "key": "A",
          "label": "First",
          "detail": "one"
        },
        {
          "key": "B",
          "label": "Second"
        },
        {
          "key": "C",
          "label": "Third"
        }
      ],
      "caller_id": null,
      "created_at": "2026-12-22T10:34:17.448815+00:00",
      "updated_at": "2026-12-22T10:34:17.448815+00:00",
      "answer_text": null,
      "answered_at": null,
      "answered_by": null,
      "content_rev": 2,
      "answer_choice": null,
      "answer_source": null,
      "comment_count": 3,
      "created_by_id": null,
      "last_comments": [
        {
          "id": id(14),
          "seq": 147,
          "body": "Agent comment after the edit.",
          "caller_id": null,
          "created_at": "2026-12-22T10:34:17.448815+00:00",
          "author_kind": "agent",
          "author_label": "fx lane"
        },
        {
          "id": id(9),
          "seq": 149,
          "body": "Owner comment.",
          "caller_id": id(5),
          "created_at": "2026-12-22T10:34:17.448815+00:00",
          "author_kind": "owner",
          "author_label": "Owner"
        }
      ],
      "created_by_kind": "agent",
      "decision_number": 24,
      "recommended_key": "A",
      "created_by_label": "fx lane",
      "last_activity_at": "2026-12-22T10:34:17.448815+00:00",
      "last_activity_by": "owner",
      "last_activity_kind": "reopened",
      "answered_content_rev": null,
      "last_owner_activity_at": "2026-12-22T10:34:17.448815+00:00"
    }
  },
  detail_d2: {
    "events": [
      {
        "id": id(18),
        "seq": 141,
        "actor_id": null,
        "caller_id": null,
        "new_value": {
          "title": "fx4292r page second",
          "options": [
            {
              "key": "A",
              "label": "First"
            },
            {
              "key": "B",
              "label": "Second"
            }
          ],
          "recommended_key": null
        },
        "old_value": null,
        "actor_kind": "agent",
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "event_type": "created",
        "actor_label": "fx lane",
        "content_rev": 1
      }
    ],
    "related": [
      {
        "id": id(3),
        "title": "fx4292r page by the owner",
        "status": "withdrawn",
        "decision_number": 26
      }
    ],
    "comments": [
      {
        "id": id(10),
        "seq": 161,
        "body": "Internal user comment.",
        "author_id": null,
        "caller_id": id(7),
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "author_kind": "agent",
        "author_label": "internal user"
      }
    ],
    "decision": {
      "id": id(11),
      "item": {
        "id": id(4),
        "title": "fx4292r page item b",
        "status": "waiting_for_user",
        "legacy_id": null,
        "item_number": 182
      },
      "title": "fx4292r page second",
      "answer": null,
      "status": "open",
      "context": "",
      "options": [
        {
          "key": "A",
          "label": "First"
        },
        {
          "key": "B",
          "label": "Second"
        }
      ],
      "caller_id": null,
      "created_at": "2026-12-22T10:34:17.448815+00:00",
      "updated_at": "2026-12-22T10:34:17.448815+00:00",
      "answer_text": null,
      "answered_at": null,
      "answered_by": null,
      "content_rev": 1,
      "answer_choice": null,
      "answer_source": null,
      "comment_count": 1,
      "created_by_id": null,
      "last_comments": [
        {
          "id": id(10),
          "seq": 161,
          "body": "Internal user comment.",
          "caller_id": id(7),
          "created_at": "2026-12-22T10:34:17.448815+00:00",
          "author_kind": "agent",
          "author_label": "internal user"
        }
      ],
      "created_by_kind": "agent",
      "decision_number": 25,
      "recommended_key": null,
      "created_by_label": "fx lane",
      "last_activity_at": "2026-12-22T10:34:17.448815+00:00",
      "last_activity_by": "agent",
      "last_activity_kind": "comment",
      "answered_content_rev": null,
      "last_owner_activity_at": null
    }
  },
  detail_d3: {
    "events": [
      {
        "id": id(19),
        "seq": 163,
        "actor_id": null,
        "caller_id": id(7),
        "new_value": {
          "title": "fx4292r page by an internal user",
          "options": [
            {
              "key": "A",
              "label": "First"
            },
            {
              "key": "B",
              "label": "Second"
            }
          ],
          "recommended_key": null
        },
        "old_value": null,
        "actor_kind": "agent",
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "event_type": "created",
        "actor_label": "internal user",
        "content_rev": 1
      }
    ],
    "related": [
      {
        "id": id(1),
        "title": "fx4292r page first, edited",
        "status": "open",
        "decision_number": 24
      }
    ],
    "comments": [],
    "decision": {
      "id": id(6),
      "item": {
        "id": id(2),
        "title": "fx4292r page item a",
        "status": "waiting_for_user",
        "legacy_id": null,
        "item_number": 181
      },
      "title": "fx4292r page by an internal user",
      "answer": null,
      "status": "open",
      "context": "",
      "options": [
        {
          "key": "A",
          "label": "First"
        },
        {
          "key": "B",
          "label": "Second"
        }
      ],
      "caller_id": id(7),
      "created_at": "2026-12-22T10:34:17.448815+00:00",
      "updated_at": "2026-12-22T10:34:17.448815+00:00",
      "answer_text": null,
      "answered_at": null,
      "answered_by": null,
      "content_rev": 1,
      "answer_choice": null,
      "answer_source": null,
      "comment_count": 0,
      "created_by_id": null,
      "last_comments": [],
      "created_by_kind": "agent",
      "decision_number": 27,
      "recommended_key": null,
      "created_by_label": "internal user",
      "last_activity_at": "2026-12-22T10:34:17.448815+00:00",
      "last_activity_by": "agent",
      "last_activity_kind": "created",
      "answered_content_rev": null,
      "last_owner_activity_at": null
    }
  },
  rev_loaded: 1,
  rev_after_owner_comment: 2,
  answer_ret: {
    "id": id(1),
    "item": {
      "id": id(2),
      "title": "fx4292r page item a",
      "status": "in_progress",
      "legacy_id": null,
      "item_number": 181
    },
    "title": "fx4292r page first, edited",
    "answer": {
      "text": null,
      "label": "First",
      "choice": "A"
    },
    "status": "answered",
    "changed": true,
    "context": "Line one.",
    "options": [
      {
        "key": "A",
        "label": "First",
        "detail": "one"
      },
      {
        "key": "B",
        "label": "Second"
      },
      {
        "key": "C",
        "label": "Third"
      }
    ],
    "caller_id": null,
    "created_at": "2026-12-22T10:34:17.448815+00:00",
    "updated_at": "2026-12-22T10:34:17.448815+00:00",
    "answer_text": null,
    "answered_at": "2026-12-22T10:34:17.448815+00:00",
    "answered_by": id(5),
    "content_rev": 2,
    "answer_choice": "A",
    "answer_source": "owner_portal",
    "comment_count": 3,
    "created_by_id": null,
    "last_comments": [
      {
        "id": id(14),
        "seq": 147,
        "body": "Agent comment after the edit.",
        "caller_id": null,
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "author_kind": "agent",
        "author_label": "fx lane"
      },
      {
        "id": id(9),
        "seq": 149,
        "body": "Owner comment.",
        "caller_id": id(5),
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "author_kind": "owner",
        "author_label": "Owner"
      }
    ],
    "created_by_kind": "agent",
    "decision_number": 24,
    "recommended_key": "A",
    "created_by_label": "fx lane",
    "last_activity_at": "2026-12-22T10:34:17.448815+00:00",
    "last_activity_by": "owner",
    "last_activity_kind": "answered",
    "answered_content_rev": 2,
    "last_owner_activity_at": "2026-12-22T10:34:17.448815+00:00"
  },
  answer_change_ret: {
    "id": id(1),
    "item": {
      "id": id(2),
      "title": "fx4292r page item a",
      "status": "in_progress",
      "legacy_id": null,
      "item_number": 181
    },
    "title": "fx4292r page first, edited",
    "answer": {
      "text": "Free text answer.",
      "label": "Other",
      "choice": "other"
    },
    "status": "answered",
    "changed": true,
    "context": "Line one.",
    "options": [
      {
        "key": "A",
        "label": "First",
        "detail": "one"
      },
      {
        "key": "B",
        "label": "Second"
      },
      {
        "key": "C",
        "label": "Third"
      }
    ],
    "caller_id": null,
    "created_at": "2026-12-22T10:34:17.448815+00:00",
    "updated_at": "2026-12-22T10:34:17.448815+00:00",
    "answer_text": "Free text answer.",
    "answered_at": "2026-12-22T10:34:17.448815+00:00",
    "answered_by": id(5),
    "content_rev": 2,
    "answer_choice": "other",
    "answer_source": "owner_portal",
    "comment_count": 3,
    "created_by_id": null,
    "last_comments": [
      {
        "id": id(14),
        "seq": 147,
        "body": "Agent comment after the edit.",
        "caller_id": null,
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "author_kind": "agent",
        "author_label": "fx lane"
      },
      {
        "id": id(9),
        "seq": 149,
        "body": "Owner comment.",
        "caller_id": id(5),
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "author_kind": "owner",
        "author_label": "Owner"
      }
    ],
    "created_by_kind": "agent",
    "decision_number": 24,
    "recommended_key": "A",
    "created_by_label": "fx lane",
    "last_activity_at": "2026-12-22T10:34:17.448815+00:00",
    "last_activity_by": "owner",
    "last_activity_kind": "answer_changed",
    "answered_content_rev": 2,
    "last_owner_activity_at": "2026-12-22T10:34:17.448815+00:00"
  },
  reopen_ret: {
    "id": id(1),
    "item": {
      "id": id(2),
      "title": "fx4292r page item a",
      "status": "waiting_for_user",
      "legacy_id": null,
      "item_number": 181
    },
    "title": "fx4292r page first, edited",
    "answer": null,
    "status": "open",
    "context": "Line one.",
    "options": [
      {
        "key": "A",
        "label": "First",
        "detail": "one"
      },
      {
        "key": "B",
        "label": "Second"
      },
      {
        "key": "C",
        "label": "Third"
      }
    ],
    "caller_id": null,
    "created_at": "2026-12-22T10:34:17.448815+00:00",
    "updated_at": "2026-12-22T10:34:17.448815+00:00",
    "answer_text": null,
    "answered_at": null,
    "answered_by": null,
    "content_rev": 2,
    "answer_choice": null,
    "answer_source": null,
    "comment_count": 3,
    "created_by_id": null,
    "last_comments": [
      {
        "id": id(14),
        "seq": 147,
        "body": "Agent comment after the edit.",
        "caller_id": null,
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "author_kind": "agent",
        "author_label": "fx lane"
      },
      {
        "id": id(9),
        "seq": 149,
        "body": "Owner comment.",
        "caller_id": id(5),
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "author_kind": "owner",
        "author_label": "Owner"
      }
    ],
    "created_by_kind": "agent",
    "decision_number": 24,
    "recommended_key": "A",
    "created_by_label": "fx lane",
    "last_activity_at": "2026-12-22T10:34:17.448815+00:00",
    "last_activity_by": "owner",
    "last_activity_kind": "reopened",
    "answered_content_rev": null,
    "last_owner_activity_at": "2026-12-22T10:34:17.448815+00:00"
  },
  withdraw_ret_owner: {
    "id": id(3),
    "item": {
      "id": id(4),
      "title": "fx4292r page item b",
      "status": "waiting_for_user",
      "legacy_id": null,
      "item_number": 182
    },
    "title": "fx4292r page by the owner",
    "answer": null,
    "status": "withdrawn",
    "context": "",
    "options": [
      {
        "key": "A",
        "label": "First"
      },
      {
        "key": "B",
        "label": "Second"
      }
    ],
    "caller_id": id(5),
    "created_at": "2026-12-22T10:34:17.448815+00:00",
    "updated_at": "2026-12-22T10:34:17.448815+00:00",
    "answer_text": null,
    "answered_at": null,
    "answered_by": null,
    "content_rev": 1,
    "answer_choice": null,
    "answer_source": null,
    "comment_count": 0,
    "created_by_id": id(5),
    "last_comments": [],
    "created_by_kind": "owner",
    "decision_number": 26,
    "recommended_key": null,
    "created_by_label": "Owner",
    "last_activity_at": "2026-12-22T10:34:17.448815+00:00",
    "last_activity_by": "owner",
    "last_activity_kind": "withdrawn",
    "answered_content_rev": null,
    "last_owner_activity_at": "2026-12-22T10:34:17.448815+00:00"
  },
  list_default: {
    "open": 3,
    "total": 4,
    "decisions": [
      {
        "id": id(6),
        "item": {
          "id": id(2),
          "title": "fx4292r page item a",
          "status": "waiting_for_user",
          "legacy_id": null,
          "item_number": 181
        },
        "title": "fx4292r page by an internal user",
        "answer": null,
        "status": "open",
        "context": "",
        "options": [
          {
            "key": "A",
            "label": "First"
          },
          {
            "key": "B",
            "label": "Second"
          }
        ],
        "caller_id": id(7),
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "updated_at": "2026-12-22T10:34:17.448815+00:00",
        "answer_text": null,
        "answered_at": null,
        "answered_by": null,
        "content_rev": 1,
        "answer_choice": null,
        "answer_source": null,
        "comment_count": 0,
        "created_by_id": null,
        "last_comments": [],
        "created_by_kind": "agent",
        "decision_number": 27,
        "recommended_key": null,
        "created_by_label": "internal user",
        "last_activity_at": "2026-12-22T10:34:17.448815+00:00",
        "last_activity_by": "agent",
        "last_activity_kind": "created",
        "answered_content_rev": null,
        "last_owner_activity_at": null
      },
      {
        "id": id(11),
        "item": {
          "id": id(4),
          "title": "fx4292r page item b",
          "status": "waiting_for_user",
          "legacy_id": null,
          "item_number": 182
        },
        "title": "fx4292r page second",
        "answer": null,
        "status": "open",
        "context": "",
        "options": [
          {
            "key": "A",
            "label": "First"
          },
          {
            "key": "B",
            "label": "Second"
          }
        ],
        "caller_id": null,
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "updated_at": "2026-12-22T10:34:17.448815+00:00",
        "answer_text": null,
        "answered_at": null,
        "answered_by": null,
        "content_rev": 1,
        "answer_choice": null,
        "answer_source": null,
        "comment_count": 1,
        "created_by_id": null,
        "last_comments": [
          {
            "id": id(10),
            "seq": 161,
            "body": "Internal user comment.",
            "caller_id": id(7),
            "created_at": "2026-12-22T10:34:17.448815+00:00",
            "author_kind": "agent",
            "author_label": "internal user"
          }
        ],
        "created_by_kind": "agent",
        "decision_number": 25,
        "recommended_key": null,
        "created_by_label": "fx lane",
        "last_activity_at": "2026-12-22T10:34:17.448815+00:00",
        "last_activity_by": "agent",
        "last_activity_kind": "comment",
        "answered_content_rev": null,
        "last_owner_activity_at": null
      },
      {
        "id": id(1),
        "item": {
          "id": id(2),
          "title": "fx4292r page item a",
          "status": "waiting_for_user",
          "legacy_id": null,
          "item_number": 181
        },
        "title": "fx4292r page first, edited",
        "answer": null,
        "status": "open",
        "context": "Line one.",
        "options": [
          {
            "key": "A",
            "label": "First",
            "detail": "one"
          },
          {
            "key": "B",
            "label": "Second"
          },
          {
            "key": "C",
            "label": "Third"
          }
        ],
        "caller_id": null,
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "updated_at": "2026-12-22T10:34:17.448815+00:00",
        "answer_text": null,
        "answered_at": null,
        "answered_by": null,
        "content_rev": 2,
        "answer_choice": null,
        "answer_source": null,
        "comment_count": 3,
        "created_by_id": null,
        "last_comments": [
          {
            "id": id(14),
            "seq": 147,
            "body": "Agent comment after the edit.",
            "caller_id": null,
            "created_at": "2026-12-22T10:34:17.448815+00:00",
            "author_kind": "agent",
            "author_label": "fx lane"
          },
          {
            "id": id(9),
            "seq": 149,
            "body": "Owner comment.",
            "caller_id": id(5),
            "created_at": "2026-12-22T10:34:17.448815+00:00",
            "author_kind": "owner",
            "author_label": "Owner"
          }
        ],
        "created_by_kind": "agent",
        "decision_number": 24,
        "recommended_key": "A",
        "created_by_label": "fx lane",
        "last_activity_at": "2026-12-22T10:34:17.448815+00:00",
        "last_activity_by": "owner",
        "last_activity_kind": "reopened",
        "answered_content_rev": null,
        "last_owner_activity_at": "2026-12-22T10:34:17.448815+00:00"
      },
      {
        "id": id(3),
        "item": {
          "id": id(4),
          "title": "fx4292r page item b",
          "status": "waiting_for_user",
          "legacy_id": null,
          "item_number": 182
        },
        "title": "fx4292r page by the owner",
        "answer": null,
        "status": "withdrawn",
        "context": "",
        "options": [
          {
            "key": "A",
            "label": "First"
          },
          {
            "key": "B",
            "label": "Second"
          }
        ],
        "caller_id": id(5),
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "updated_at": "2026-12-22T10:34:17.448815+00:00",
        "answer_text": null,
        "answered_at": null,
        "answered_by": null,
        "content_rev": 1,
        "answer_choice": null,
        "answer_source": null,
        "comment_count": 0,
        "created_by_id": id(5),
        "last_comments": [],
        "created_by_kind": "owner",
        "decision_number": 26,
        "recommended_key": null,
        "created_by_label": "Owner",
        "last_activity_at": "2026-12-22T10:34:17.448815+00:00",
        "last_activity_by": "owner",
        "last_activity_kind": "withdrawn",
        "answered_content_rev": null,
        "last_owner_activity_at": "2026-12-22T10:34:17.448815+00:00"
      }
    ]
  },
  item_a: {
    "open": 2,
    "decisions": [
      {
        "id": id(1),
        "item": {
          "id": id(2),
          "title": "fx4292r page item a",
          "status": "waiting_for_user",
          "legacy_id": null,
          "item_number": 181
        },
        "title": "fx4292r page first, edited",
        "answer": null,
        "status": "open",
        "context": "Line one.",
        "options": [
          {
            "key": "A",
            "label": "First",
            "detail": "one"
          },
          {
            "key": "B",
            "label": "Second"
          },
          {
            "key": "C",
            "label": "Third"
          }
        ],
        "caller_id": null,
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "updated_at": "2026-12-22T10:34:17.448815+00:00",
        "answer_text": null,
        "answered_at": null,
        "answered_by": null,
        "content_rev": 2,
        "answer_choice": null,
        "answer_source": null,
        "comment_count": 3,
        "created_by_id": null,
        "last_comments": [
          {
            "id": id(14),
            "seq": 147,
            "body": "Agent comment after the edit.",
            "caller_id": null,
            "created_at": "2026-12-22T10:34:17.448815+00:00",
            "author_kind": "agent",
            "author_label": "fx lane"
          },
          {
            "id": id(9),
            "seq": 149,
            "body": "Owner comment.",
            "caller_id": id(5),
            "created_at": "2026-12-22T10:34:17.448815+00:00",
            "author_kind": "owner",
            "author_label": "Owner"
          }
        ],
        "created_by_kind": "agent",
        "decision_number": 24,
        "recommended_key": "A",
        "created_by_label": "fx lane",
        "last_activity_at": "2026-12-22T10:34:17.448815+00:00",
        "last_activity_by": "owner",
        "last_activity_kind": "reopened",
        "answered_content_rev": null,
        "last_owner_activity_at": "2026-12-22T10:34:17.448815+00:00"
      },
      {
        "id": id(6),
        "item": {
          "id": id(2),
          "title": "fx4292r page item a",
          "status": "waiting_for_user",
          "legacy_id": null,
          "item_number": 181
        },
        "title": "fx4292r page by an internal user",
        "answer": null,
        "status": "open",
        "context": "",
        "options": [
          {
            "key": "A",
            "label": "First"
          },
          {
            "key": "B",
            "label": "Second"
          }
        ],
        "caller_id": id(7),
        "created_at": "2026-12-22T10:34:17.448815+00:00",
        "updated_at": "2026-12-22T10:34:17.448815+00:00",
        "answer_text": null,
        "answered_at": null,
        "answered_by": null,
        "content_rev": 1,
        "answer_choice": null,
        "answer_source": null,
        "comment_count": 0,
        "created_by_id": null,
        "last_comments": [],
        "created_by_kind": "agent",
        "decision_number": 27,
        "recommended_key": null,
        "created_by_label": "internal user",
        "last_activity_at": "2026-12-22T10:34:17.448815+00:00",
        "last_activity_by": "agent",
        "last_activity_kind": "created",
        "answered_content_rev": null,
        "last_owner_activity_at": null
      }
    ]
  },
  waiting: {
    "open": 3,
    "agent_wrote_last": 2
  },
  err_stale_revision: {
    "code": "PT409",
    "hint": null,
    "details": "shown revision 1, current revision 2",
    "message": "The decision changed, review it again"
  },
  err_null_revision: {
    "code": "22004",
    "hint": null,
    "details": null,
    "message": "The content revision shown is required"
  },
  err_answer_internal: {
    "code": "42501",
    "hint": null,
    "details": null,
    "message": "Access denied: not on the decision owner list"
  },
  err_withdraw_internal: {
    "code": "42501",
    "hint": null,
    "details": null,
    "message": "Access denied: only the decision owner can withdraw from the portal"
  },
  item_empty: {
    "open": 0,
    "decisions": []
  },
  err_key_with_text: {
    "code": "P0001",
    "hint": null,
    "details": null,
    "message": "Only Other takes a text"
  },
  err_not_found: {
    "code": "P0002",
    "hint": null,
    "details": null,
    "message": `Decision not found: ${id(20)}`
  },
  err_not_owner: {
    "code": "42501",
    "hint": null,
    "details": null,
    "message": "Access denied: not on the decision owner list"
  },
  err_other_blank: {
    "code": "P0001",
    "hint": null,
    "details": null,
    "message": "Other needs a text"
  },
  err_owner_not_portal: {
    "code": "42501",
    "hint": null,
    "details": null,
    "message": "Access denied: owner answers are accepted from the admin portal only"
  },
  err_reopen_open: {
    "code": "P0001",
    "hint": null,
    "details": null,
    "message": "The decision is already open"
  },
  err_stranger_list: {
    "code": "42501",
    "hint": null,
    "details": null,
    "message": "Access denied: internal role required"
  },
  err_unknown_option: {
    "code": "P0001",
    "hint": null,
    "details": null,
    "message": "Unknown option: Z"
  },
  err_withdrawn: {
    "code": "P0001",
    "hint": null,
    "details": null,
    "message": "A withdrawn decision cannot be answered; reopen it first"
  },
};

/** PostgREST error body as supabase-js returns it: a plain object, not an Error. */
export type RpcError = { code: string; message: string; details: string | null; hint: string | null };

/**
 * DERIVED: PostgREST "function not found" body (code PGRST202), shape from the
 * captured refusals ({code, message, details, hint}); the message text follows the
 * PostgREST 12 wording and was not captured here.
 */
export const derivedFunctionMissing: RpcError = {
  code: 'PGRST202',
  message: 'Could not find the function public.pm_get_decision_detail(p_decision_id) in the schema cache',
  details: null,
  hint: null,
};

/**
 * DERIVED: no capture of pm_decision_viewer_is_owner's refusal exists. The shape is the one
 * PostgREST gives for a function the role may not execute (code 42501, same keys as the
 * captured refusals above); the message text is not transcribed from a run.
 */
export const derivedViewerIsOwnerAnonRefused = {
  code: '42501',
  hint: null,
  details: null,
  message: 'permission denied for function pm_decision_viewer_is_owner',
};
