/**
 * BACKLOG-4292 decisions page fixtures, TRANSCRIBED from one real run of
 * supabase/tests/backlog-4292/fixture-pages-4292.sql (md5 331276a52088e575ae7f9e2235b64bb5)
 * on the hosted test database, rolled back (SR review: pm_comments 608db4f3).
 * Answer md5 e012b5af33a75eb1210eaa3ba4c6fcdf, 26251 characters.
 *
 * Keys, shapes, strings, nulls and order are as captured. Only ids are replaced:
 * every real uuid maps to one generated id(n), the same real id always to the same n.
 * Not edited by hand; regenerate from the answer file.
 *
 * Shapes the capture does not contain are at the bottom, each marked DERIVED.
 */

import type {
  DecisionAnswerResult,
  DecisionCommentResult,
  DecisionDetailResponse,
  ItemDecisionsResponse,
  PmDecision,
} from '@/lib/pm-types';

/** Generated stand-in ids (no literal uuid in the repo). */
export const id = (n: number): string => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`;

export const FX = {
  create_ret: {
    "id": id(1),
    "item": {
      "id": id(2),
      "title": "fx4292 page item a",
      "status": "waiting_for_user",
      "legacy_id": null,
      "item_number": 158
    },
    "title": "fx4292 page first",
    "answer": null,
    "status": "open",
    "context": "Line one.\nLine two.",
    "options": [
      {
        "key": "A",
        "label": "First",
        "detail": "Detail A"
      },
      {
        "key": "B",
        "label": "Second"
      },
      {
        "key": "C",
        "label": "Third",
        "detail": null
      }
    ],
    "created_at": "2026-12-22T09:30:07.223274+00:00",
    "updated_at": "2026-12-22T09:30:07.223274+00:00",
    "answer_text": null,
    "answered_at": null,
    "answered_by": null,
    "answer_choice": null,
    "answer_source": null,
    "comment_count": 0,
    "created_by_id": null,
    "last_comments": [],
    "created_by_kind": "agent",
    "decision_number": 1,
    "recommended_key": "A",
    "created_by_label": "fx lane",
    "last_activity_at": "2026-12-22T09:30:07.223274+00:00",
    "last_activity_by": "agent",
    "last_activity_kind": "created",
    "last_owner_activity_at": null
  },
  comment_ret_agent: {
    "id": id(3),
    "seq": 8,
    "body": "Agent comment one.",
    "created_at": "2026-12-22T09:30:07.223274+00:00",
    "author_kind": "agent",
    "decision_id": id(1),
    "author_label": "fx lane"
  },
  comment_ret_owner: {
    "id": id(4),
    "seq": 16,
    "body": "Owner comment.",
    "created_at": "2026-12-22T09:30:07.223274+00:00",
    "author_kind": "owner",
    "decision_id": id(1),
    "author_label": "Owner"
  },
  comment_ret_non_owner: {
    "id": id(5),
    "seq": 26,
    "body": "Non-owner internal comment.",
    "created_at": "2026-12-22T09:30:07.223274+00:00",
    "author_kind": "agent",
    "decision_id": id(6),
    "author_label": "agent"
  },
  withdraw_ret: {
    "id": id(7),
    "item": {
      "id": id(2),
      "title": "fx4292 page item a",
      "status": "waiting_for_user",
      "legacy_id": null,
      "item_number": 158
    },
    "title": "fx4292 page second",
    "answer": null,
    "status": "withdrawn",
    "context": "",
    "options": [
      {
        "key": "A",
        "label": "Yes"
      },
      {
        "key": "B",
        "label": "No"
      }
    ],
    "created_at": "2026-12-22T09:30:07.223274+00:00",
    "updated_at": "2026-12-22T09:30:07.223274+00:00",
    "answer_text": null,
    "answered_at": null,
    "answered_by": null,
    "answer_choice": null,
    "answer_source": null,
    "comment_count": 0,
    "created_by_id": null,
    "last_comments": [],
    "created_by_kind": "agent",
    "decision_number": 2,
    "recommended_key": null,
    "created_by_label": "agent",
    "last_activity_at": "2026-12-22T09:30:07.223274+00:00",
    "last_activity_by": "agent",
    "last_activity_kind": "withdrawn",
    "last_owner_activity_at": null
  },
  answer_ret: {
    "id": id(1),
    "item": {
      "id": id(2),
      "title": "fx4292 page item a",
      "status": "in_progress",
      "legacy_id": null,
      "item_number": 158
    },
    "title": "fx4292 page first",
    "answer": {
      "text": null,
      "label": "Second",
      "choice": "B"
    },
    "status": "answered",
    "changed": true,
    "context": "Line one.\nLine two.",
    "options": [
      {
        "key": "A",
        "label": "First",
        "detail": "Detail A"
      },
      {
        "key": "B",
        "label": "Second"
      },
      {
        "key": "C",
        "label": "Third",
        "detail": null
      }
    ],
    "created_at": "2026-12-22T09:30:07.223274+00:00",
    "updated_at": "2026-12-22T09:30:07.223274+00:00",
    "answer_text": null,
    "answered_at": "2026-12-22T09:30:07.223274+00:00",
    "answered_by": id(8),
    "answer_choice": "B",
    "answer_source": "owner_portal",
    "comment_count": 3,
    "created_by_id": null,
    "last_comments": [
      {
        "id": id(9),
        "seq": 10,
        "body": "Agent comment two.",
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "author_kind": "agent",
        "author_label": "agent"
      },
      {
        "id": id(4),
        "seq": 16,
        "body": "Owner comment.",
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "author_kind": "owner",
        "author_label": "Owner"
      }
    ],
    "created_by_kind": "agent",
    "decision_number": 1,
    "recommended_key": "A",
    "created_by_label": "fx lane",
    "last_activity_at": "2026-12-22T09:30:07.223274+00:00",
    "last_activity_by": "owner",
    "last_activity_kind": "answered",
    "last_owner_activity_at": "2026-12-22T09:30:07.223274+00:00"
  },
  answer_same_ret: {
    "id": id(1),
    "item": {
      "id": id(2),
      "title": "fx4292 page item a",
      "status": "in_progress",
      "legacy_id": null,
      "item_number": 158
    },
    "title": "fx4292 page first",
    "answer": {
      "text": null,
      "label": "Second",
      "choice": "B"
    },
    "status": "answered",
    "changed": false,
    "context": "Line one.\nLine two.",
    "options": [
      {
        "key": "A",
        "label": "First",
        "detail": "Detail A"
      },
      {
        "key": "B",
        "label": "Second"
      },
      {
        "key": "C",
        "label": "Third",
        "detail": null
      }
    ],
    "created_at": "2026-12-22T09:30:07.223274+00:00",
    "updated_at": "2026-12-22T09:30:07.223274+00:00",
    "answer_text": null,
    "answered_at": "2026-12-22T09:30:07.223274+00:00",
    "answered_by": id(8),
    "answer_choice": "B",
    "answer_source": "owner_portal",
    "comment_count": 3,
    "created_by_id": null,
    "last_comments": [
      {
        "id": id(9),
        "seq": 10,
        "body": "Agent comment two.",
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "author_kind": "agent",
        "author_label": "agent"
      },
      {
        "id": id(4),
        "seq": 16,
        "body": "Owner comment.",
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "author_kind": "owner",
        "author_label": "Owner"
      }
    ],
    "created_by_kind": "agent",
    "decision_number": 1,
    "recommended_key": "A",
    "created_by_label": "fx lane",
    "last_activity_at": "2026-12-22T09:30:07.223274+00:00",
    "last_activity_by": "owner",
    "last_activity_kind": "answered",
    "last_owner_activity_at": "2026-12-22T09:30:07.223274+00:00"
  },
  answer_change_ret: {
    "id": id(1),
    "item": {
      "id": id(2),
      "title": "fx4292 page item a",
      "status": "in_progress",
      "legacy_id": null,
      "item_number": 158
    },
    "title": "fx4292 page first",
    "answer": {
      "text": "Free text answer.",
      "label": "Other",
      "choice": "other"
    },
    "status": "answered",
    "changed": true,
    "context": "Line one.\nLine two.",
    "options": [
      {
        "key": "A",
        "label": "First",
        "detail": "Detail A"
      },
      {
        "key": "B",
        "label": "Second"
      },
      {
        "key": "C",
        "label": "Third",
        "detail": null
      }
    ],
    "created_at": "2026-12-22T09:30:07.223274+00:00",
    "updated_at": "2026-12-22T09:30:07.223274+00:00",
    "answer_text": "Free text answer.",
    "answered_at": "2026-12-22T09:30:07.223274+00:00",
    "answered_by": id(8),
    "answer_choice": "other",
    "answer_source": "owner_portal",
    "comment_count": 3,
    "created_by_id": null,
    "last_comments": [
      {
        "id": id(9),
        "seq": 10,
        "body": "Agent comment two.",
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "author_kind": "agent",
        "author_label": "agent"
      },
      {
        "id": id(4),
        "seq": 16,
        "body": "Owner comment.",
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "author_kind": "owner",
        "author_label": "Owner"
      }
    ],
    "created_by_kind": "agent",
    "decision_number": 1,
    "recommended_key": "A",
    "created_by_label": "fx lane",
    "last_activity_at": "2026-12-22T09:30:07.223274+00:00",
    "last_activity_by": "owner",
    "last_activity_kind": "answer_changed",
    "last_owner_activity_at": "2026-12-22T09:30:07.223274+00:00"
  },
  reopen_ret: {
    "id": id(1),
    "item": {
      "id": id(2),
      "title": "fx4292 page item a",
      "status": "waiting_for_user",
      "legacy_id": null,
      "item_number": 158
    },
    "title": "fx4292 page first",
    "answer": null,
    "status": "open",
    "context": "Line one.\nLine two.",
    "options": [
      {
        "key": "A",
        "label": "First",
        "detail": "Detail A"
      },
      {
        "key": "B",
        "label": "Second"
      },
      {
        "key": "C",
        "label": "Third",
        "detail": null
      }
    ],
    "created_at": "2026-12-22T09:30:07.223274+00:00",
    "updated_at": "2026-12-22T09:30:07.223274+00:00",
    "answer_text": null,
    "answered_at": null,
    "answered_by": null,
    "answer_choice": null,
    "answer_source": null,
    "comment_count": 3,
    "created_by_id": null,
    "last_comments": [
      {
        "id": id(9),
        "seq": 10,
        "body": "Agent comment two.",
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "author_kind": "agent",
        "author_label": "agent"
      },
      {
        "id": id(4),
        "seq": 16,
        "body": "Owner comment.",
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "author_kind": "owner",
        "author_label": "Owner"
      }
    ],
    "created_by_kind": "agent",
    "decision_number": 1,
    "recommended_key": "A",
    "created_by_label": "fx lane",
    "last_activity_at": "2026-12-22T09:30:07.223274+00:00",
    "last_activity_by": "owner",
    "last_activity_kind": "reopened",
    "last_owner_activity_at": "2026-12-22T09:30:07.223274+00:00"
  },
  answer_again_ret: {
    "id": id(1),
    "item": {
      "id": id(2),
      "title": "fx4292 page item a",
      "status": "in_progress",
      "legacy_id": null,
      "item_number": 158
    },
    "title": "fx4292 page first",
    "answer": {
      "text": null,
      "label": "First",
      "choice": "A"
    },
    "status": "answered",
    "changed": true,
    "context": "Line one.\nLine two.",
    "options": [
      {
        "key": "A",
        "label": "First",
        "detail": "Detail A"
      },
      {
        "key": "B",
        "label": "Second"
      },
      {
        "key": "C",
        "label": "Third",
        "detail": null
      }
    ],
    "created_at": "2026-12-22T09:30:07.223274+00:00",
    "updated_at": "2026-12-22T09:30:07.223274+00:00",
    "answer_text": null,
    "answered_at": "2026-12-22T09:30:07.223274+00:00",
    "answered_by": id(8),
    "answer_choice": "A",
    "answer_source": "owner_portal",
    "comment_count": 3,
    "created_by_id": null,
    "last_comments": [
      {
        "id": id(9),
        "seq": 10,
        "body": "Agent comment two.",
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "author_kind": "agent",
        "author_label": "agent"
      },
      {
        "id": id(4),
        "seq": 16,
        "body": "Owner comment.",
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "author_kind": "owner",
        "author_label": "Owner"
      }
    ],
    "created_by_kind": "agent",
    "decision_number": 1,
    "recommended_key": "A",
    "created_by_label": "fx lane",
    "last_activity_at": "2026-12-22T09:30:07.223274+00:00",
    "last_activity_by": "owner",
    "last_activity_kind": "answered",
    "last_owner_activity_at": "2026-12-22T09:30:07.223274+00:00"
  },
  list_default: {
    "open": 1,
    "total": 3,
    "decisions": [
      {
        "id": id(6),
        "item": {
          "id": id(10),
          "title": "fx4292 page item b",
          "status": "waiting_for_user",
          "legacy_id": null,
          "item_number": 159
        },
        "title": "fx4292 page third edited",
        "answer": null,
        "status": "open",
        "context": "ctx",
        "options": [
          {
            "key": "X1",
            "label": "One"
          },
          {
            "key": "X2",
            "label": "Two"
          }
        ],
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "updated_at": "2026-12-22T09:30:07.223274+00:00",
        "answer_text": null,
        "answered_at": null,
        "answered_by": null,
        "answer_choice": null,
        "answer_source": null,
        "comment_count": 0,
        "created_by_id": null,
        "last_comments": [],
        "created_by_kind": "agent",
        "decision_number": 3,
        "recommended_key": "X2",
        "created_by_label": "Owner.",
        "last_activity_at": "2026-12-22T09:30:07.223274+00:00",
        "last_activity_by": "agent",
        "last_activity_kind": "edited",
        "last_owner_activity_at": null
      },
      {
        "id": id(1),
        "item": {
          "id": id(2),
          "title": "fx4292 page item a",
          "status": "in_progress",
          "legacy_id": null,
          "item_number": 158
        },
        "title": "fx4292 page first",
        "answer": {
          "text": null,
          "label": "First",
          "choice": "A"
        },
        "status": "answered",
        "context": "Line one.\nLine two.",
        "options": [
          {
            "key": "A",
            "label": "First",
            "detail": "Detail A"
          },
          {
            "key": "B",
            "label": "Second"
          },
          {
            "key": "C",
            "label": "Third",
            "detail": null
          }
        ],
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "updated_at": "2026-12-22T09:30:07.223274+00:00",
        "answer_text": null,
        "answered_at": "2026-12-22T09:30:07.223274+00:00",
        "answered_by": id(8),
        "answer_choice": "A",
        "answer_source": "owner_portal",
        "comment_count": 3,
        "created_by_id": null,
        "last_comments": [
          {
            "id": id(9),
            "seq": 10,
            "body": "Agent comment two.",
            "created_at": "2026-12-22T09:30:07.223274+00:00",
            "author_kind": "agent",
            "author_label": "agent"
          },
          {
            "id": id(4),
            "seq": 16,
            "body": "Owner comment.",
            "created_at": "2026-12-22T09:30:07.223274+00:00",
            "author_kind": "owner",
            "author_label": "Owner"
          }
        ],
        "created_by_kind": "agent",
        "decision_number": 1,
        "recommended_key": "A",
        "created_by_label": "fx lane",
        "last_activity_at": "2026-12-22T09:30:07.223274+00:00",
        "last_activity_by": "owner",
        "last_activity_kind": "answered",
        "last_owner_activity_at": "2026-12-22T09:30:07.223274+00:00"
      },
      {
        "id": id(7),
        "item": {
          "id": id(2),
          "title": "fx4292 page item a",
          "status": "in_progress",
          "legacy_id": null,
          "item_number": 158
        },
        "title": "fx4292 page second",
        "answer": null,
        "status": "withdrawn",
        "context": "",
        "options": [
          {
            "key": "A",
            "label": "Yes"
          },
          {
            "key": "B",
            "label": "No"
          }
        ],
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "updated_at": "2026-12-22T09:30:07.223274+00:00",
        "answer_text": null,
        "answered_at": null,
        "answered_by": null,
        "answer_choice": null,
        "answer_source": null,
        "comment_count": 0,
        "created_by_id": null,
        "last_comments": [],
        "created_by_kind": "agent",
        "decision_number": 2,
        "recommended_key": null,
        "created_by_label": "agent",
        "last_activity_at": "2026-12-22T09:30:07.223274+00:00",
        "last_activity_by": "agent",
        "last_activity_kind": "withdrawn",
        "last_owner_activity_at": null
      }
    ]
  },
  list_filtered: {
    "open": 1,
    "total": 1,
    "decisions": [
      {
        "id": id(6),
        "item": {
          "id": id(10),
          "title": "fx4292 page item b",
          "status": "waiting_for_user",
          "legacy_id": null,
          "item_number": 159
        },
        "title": "fx4292 page third edited",
        "answer": null,
        "status": "open",
        "context": "ctx",
        "options": [
          {
            "key": "X1",
            "label": "One"
          },
          {
            "key": "X2",
            "label": "Two"
          }
        ],
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "updated_at": "2026-12-22T09:30:07.223274+00:00",
        "answer_text": null,
        "answered_at": null,
        "answered_by": null,
        "answer_choice": null,
        "answer_source": null,
        "comment_count": 0,
        "created_by_id": null,
        "last_comments": [],
        "created_by_kind": "agent",
        "decision_number": 3,
        "recommended_key": "X2",
        "created_by_label": "Owner.",
        "last_activity_at": "2026-12-22T09:30:07.223274+00:00",
        "last_activity_by": "agent",
        "last_activity_kind": "edited",
        "last_owner_activity_at": null
      }
    ]
  },
  detail_d1: {
    "events": [
      {
        "id": id(11),
        "seq": 2,
        "actor_id": null,
        "new_value": {
          "title": "fx4292 page first",
          "options": [
            {
              "key": "A",
              "label": "First",
              "detail": "Detail A"
            },
            {
              "key": "B",
              "label": "Second"
            },
            {
              "key": "C",
              "label": "Third",
              "detail": null
            }
          ],
          "recommended_key": "A"
        },
        "old_value": null,
        "actor_kind": "agent",
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "event_type": "created",
        "actor_label": "fx lane"
      },
      {
        "id": id(12),
        "seq": 18,
        "actor_id": id(8),
        "new_value": {
          "answer": {
            "text": null,
            "label": "Second",
            "choice": "B"
          },
          "status": "answered"
        },
        "old_value": {
          "answer": null,
          "status": "open"
        },
        "actor_kind": "owner",
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "event_type": "answered",
        "actor_label": null
      },
      {
        "id": id(13),
        "seq": 20,
        "actor_id": id(8),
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
            "label": "Second",
            "choice": "B"
          },
          "status": "answered"
        },
        "actor_kind": "owner",
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "event_type": "answer_changed",
        "actor_label": null
      },
      {
        "id": id(14),
        "seq": 22,
        "actor_id": id(8),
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
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "event_type": "reopened",
        "actor_label": null
      },
      {
        "id": id(15),
        "seq": 24,
        "actor_id": id(8),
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
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "event_type": "answered",
        "actor_label": null
      }
    ],
    "related": [
      {
        "id": id(7),
        "title": "fx4292 page second",
        "status": "withdrawn",
        "decision_number": 2
      }
    ],
    "comments": [
      {
        "id": id(3),
        "seq": 8,
        "body": "Agent comment one.",
        "author_id": null,
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "author_kind": "agent",
        "author_label": "fx lane"
      },
      {
        "id": id(9),
        "seq": 10,
        "body": "Agent comment two.",
        "author_id": null,
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "author_kind": "agent",
        "author_label": "agent"
      },
      {
        "id": id(4),
        "seq": 16,
        "body": "Owner comment.",
        "author_id": id(8),
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "author_kind": "owner",
        "author_label": "Owner"
      }
    ],
    "decision": {
      "id": id(1),
      "item": {
        "id": id(2),
        "title": "fx4292 page item a",
        "status": "in_progress",
        "legacy_id": null,
        "item_number": 158
      },
      "title": "fx4292 page first",
      "answer": {
        "text": null,
        "label": "First",
        "choice": "A"
      },
      "status": "answered",
      "context": "Line one.\nLine two.",
      "options": [
        {
          "key": "A",
          "label": "First",
          "detail": "Detail A"
        },
        {
          "key": "B",
          "label": "Second"
        },
        {
          "key": "C",
          "label": "Third",
          "detail": null
        }
      ],
      "created_at": "2026-12-22T09:30:07.223274+00:00",
      "updated_at": "2026-12-22T09:30:07.223274+00:00",
      "answer_text": null,
      "answered_at": "2026-12-22T09:30:07.223274+00:00",
      "answered_by": id(8),
      "answer_choice": "A",
      "answer_source": "owner_portal",
      "comment_count": 3,
      "created_by_id": null,
      "last_comments": [
        {
          "id": id(9),
          "seq": 10,
          "body": "Agent comment two.",
          "created_at": "2026-12-22T09:30:07.223274+00:00",
          "author_kind": "agent",
          "author_label": "agent"
        },
        {
          "id": id(4),
          "seq": 16,
          "body": "Owner comment.",
          "created_at": "2026-12-22T09:30:07.223274+00:00",
          "author_kind": "owner",
          "author_label": "Owner"
        }
      ],
      "created_by_kind": "agent",
      "decision_number": 1,
      "recommended_key": "A",
      "created_by_label": "fx lane",
      "last_activity_at": "2026-12-22T09:30:07.223274+00:00",
      "last_activity_by": "owner",
      "last_activity_kind": "answered",
      "last_owner_activity_at": "2026-12-22T09:30:07.223274+00:00"
    }
  },
  detail_d2: {
    "events": [
      {
        "id": id(16),
        "seq": 4,
        "actor_id": null,
        "new_value": {
          "title": "fx4292 page second",
          "options": [
            {
              "key": "A",
              "label": "Yes"
            },
            {
              "key": "B",
              "label": "No"
            }
          ],
          "recommended_key": null
        },
        "old_value": null,
        "actor_kind": "agent",
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "event_type": "created",
        "actor_label": "agent"
      },
      {
        "id": id(17),
        "seq": 12,
        "actor_id": null,
        "new_value": {
          "answer": null,
          "status": "withdrawn"
        },
        "old_value": {
          "answer": null,
          "status": "open"
        },
        "actor_kind": "agent",
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "event_type": "withdrawn",
        "actor_label": "fx other lane"
      }
    ],
    "related": [
      {
        "id": id(1),
        "title": "fx4292 page first",
        "status": "answered",
        "decision_number": 1
      }
    ],
    "comments": [],
    "decision": {
      "id": id(7),
      "item": {
        "id": id(2),
        "title": "fx4292 page item a",
        "status": "in_progress",
        "legacy_id": null,
        "item_number": 158
      },
      "title": "fx4292 page second",
      "answer": null,
      "status": "withdrawn",
      "context": "",
      "options": [
        {
          "key": "A",
          "label": "Yes"
        },
        {
          "key": "B",
          "label": "No"
        }
      ],
      "created_at": "2026-12-22T09:30:07.223274+00:00",
      "updated_at": "2026-12-22T09:30:07.223274+00:00",
      "answer_text": null,
      "answered_at": null,
      "answered_by": null,
      "answer_choice": null,
      "answer_source": null,
      "comment_count": 0,
      "created_by_id": null,
      "last_comments": [],
      "created_by_kind": "agent",
      "decision_number": 2,
      "recommended_key": null,
      "created_by_label": "agent",
      "last_activity_at": "2026-12-22T09:30:07.223274+00:00",
      "last_activity_by": "agent",
      "last_activity_kind": "withdrawn",
      "last_owner_activity_at": null
    }
  },
  detail_d3: {
    "events": [
      {
        "id": id(18),
        "seq": 6,
        "actor_id": null,
        "new_value": {
          "title": "fx4292 page third",
          "options": [
            {
              "key": "X1",
              "label": "One"
            },
            {
              "key": "X2",
              "label": "Two"
            }
          ],
          "recommended_key": "X2"
        },
        "old_value": null,
        "actor_kind": "agent",
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "event_type": "created",
        "actor_label": "Owner."
      },
      {
        "id": id(19),
        "seq": 14,
        "actor_id": null,
        "new_value": {
          "title": "fx4292 page third edited",
          "context": "ctx",
          "options": [
            {
              "key": "X1",
              "label": "One"
            },
            {
              "key": "X2",
              "label": "Two"
            }
          ],
          "recommended_key": "X2"
        },
        "old_value": {
          "title": "fx4292 page third",
          "context": "ctx",
          "options": [
            {
              "key": "X1",
              "label": "One"
            },
            {
              "key": "X2",
              "label": "Two"
            }
          ],
          "recommended_key": "X2"
        },
        "actor_kind": "agent",
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "event_type": "edited",
        "actor_label": "fx editor"
      }
    ],
    "related": [],
    "comments": [],
    "decision": {
      "id": id(6),
      "item": {
        "id": id(10),
        "title": "fx4292 page item b",
        "status": "waiting_for_user",
        "legacy_id": null,
        "item_number": 159
      },
      "title": "fx4292 page third edited",
      "answer": null,
      "status": "open",
      "context": "ctx",
      "options": [
        {
          "key": "X1",
          "label": "One"
        },
        {
          "key": "X2",
          "label": "Two"
        }
      ],
      "created_at": "2026-12-22T09:30:07.223274+00:00",
      "updated_at": "2026-12-22T09:30:07.223274+00:00",
      "answer_text": null,
      "answered_at": null,
      "answered_by": null,
      "answer_choice": null,
      "answer_source": null,
      "comment_count": 0,
      "created_by_id": null,
      "last_comments": [],
      "created_by_kind": "agent",
      "decision_number": 3,
      "recommended_key": "X2",
      "created_by_label": "Owner.",
      "last_activity_at": "2026-12-22T09:30:07.223274+00:00",
      "last_activity_by": "agent",
      "last_activity_kind": "edited",
      "last_owner_activity_at": null
    }
  },
  item_a: {
    "open": 0,
    "decisions": [
      {
        "id": id(1),
        "item": {
          "id": id(2),
          "title": "fx4292 page item a",
          "status": "in_progress",
          "legacy_id": null,
          "item_number": 158
        },
        "title": "fx4292 page first",
        "answer": {
          "text": null,
          "label": "First",
          "choice": "A"
        },
        "status": "answered",
        "context": "Line one.\nLine two.",
        "options": [
          {
            "key": "A",
            "label": "First",
            "detail": "Detail A"
          },
          {
            "key": "B",
            "label": "Second"
          },
          {
            "key": "C",
            "label": "Third",
            "detail": null
          }
        ],
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "updated_at": "2026-12-22T09:30:07.223274+00:00",
        "answer_text": null,
        "answered_at": "2026-12-22T09:30:07.223274+00:00",
        "answered_by": id(8),
        "answer_choice": "A",
        "answer_source": "owner_portal",
        "comment_count": 3,
        "created_by_id": null,
        "last_comments": [
          {
            "id": id(9),
            "seq": 10,
            "body": "Agent comment two.",
            "created_at": "2026-12-22T09:30:07.223274+00:00",
            "author_kind": "agent",
            "author_label": "agent"
          },
          {
            "id": id(4),
            "seq": 16,
            "body": "Owner comment.",
            "created_at": "2026-12-22T09:30:07.223274+00:00",
            "author_kind": "owner",
            "author_label": "Owner"
          }
        ],
        "created_by_kind": "agent",
        "decision_number": 1,
        "recommended_key": "A",
        "created_by_label": "fx lane",
        "last_activity_at": "2026-12-22T09:30:07.223274+00:00",
        "last_activity_by": "owner",
        "last_activity_kind": "answered",
        "last_owner_activity_at": "2026-12-22T09:30:07.223274+00:00"
      },
      {
        "id": id(7),
        "item": {
          "id": id(2),
          "title": "fx4292 page item a",
          "status": "in_progress",
          "legacy_id": null,
          "item_number": 158
        },
        "title": "fx4292 page second",
        "answer": null,
        "status": "withdrawn",
        "context": "",
        "options": [
          {
            "key": "A",
            "label": "Yes"
          },
          {
            "key": "B",
            "label": "No"
          }
        ],
        "created_at": "2026-12-22T09:30:07.223274+00:00",
        "updated_at": "2026-12-22T09:30:07.223274+00:00",
        "answer_text": null,
        "answered_at": null,
        "answered_by": null,
        "answer_choice": null,
        "answer_source": null,
        "comment_count": 0,
        "created_by_id": null,
        "last_comments": [],
        "created_by_kind": "agent",
        "decision_number": 2,
        "recommended_key": null,
        "created_by_label": "agent",
        "last_activity_at": "2026-12-22T09:30:07.223274+00:00",
        "last_activity_by": "agent",
        "last_activity_kind": "withdrawn",
        "last_owner_activity_at": null
      }
    ]
  },
  item_empty: {
    "open": 0,
    "decisions": []
  },
  waiting: {
    "open": 1,
    "agent_wrote_last": 1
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
    "message": `Decision not found: ${id(10)}`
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

export const fx = {
  createRet: FX.create_ret as PmDecision,
  answerRet: FX.answer_ret as DecisionAnswerResult,
  answerSameRet: FX.answer_same_ret as DecisionAnswerResult,
  answerChangeRet: FX.answer_change_ret as DecisionAnswerResult,
  withdrawRet: FX.withdraw_ret as PmDecision,
  commentAgent: FX.comment_ret_agent as DecisionCommentResult,
  commentOwner: FX.comment_ret_owner as DecisionCommentResult,
  commentNonOwner: FX.comment_ret_non_owner as DecisionCommentResult,
  detailAnswered: FX.detail_d1 as DecisionDetailResponse,
  detailWithdrawn: FX.detail_d2 as DecisionDetailResponse,
  detailOpen: FX.detail_d3 as DecisionDetailResponse,
  itemA: FX.item_a as ItemDecisionsResponse,
  itemEmpty: FX.item_empty as ItemDecisionsResponse,
};

/**
 * DERIVED (not in the capture): an item with one OPEN decision, as
 * pm_list_item_decisions returns it. Built from the captured item_empty envelope
 * (R:237-240) with the captured open decision detail_d3.decision in it and
 * open = 1 (R:240 counts status 'open').
 */
export const derivedItemWithOpen: ItemDecisionsResponse = {
  open: 1,
  decisions: [FX.detail_d3.decision as PmDecision, ...(FX.item_a.decisions as PmDecision[])],
};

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
