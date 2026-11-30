import json
import logging
import boto3
import uuid
import urllib.request
import urllib.error
from datetime import datetime, timezone
from decimal import Decimal
from boto3.dynamodb.conditions import Key

logger = logging.getLogger()
logger.setLevel(logging.INFO)

dynamodb = boto3.resource('dynamodb')
table = dynamodb.Table('Bus-TrackerDB')

# URL pública de Ngrok + ruta exacta del webhook en tu backend
WEBHOOK_URL = "https://proposal-reckless-unadvised.ngrok-free.dev/api/aws/webhook/bus-location"
WEBHOOK_SECRET = "costabus_aws_secret_2026"

HEADERS = {
    'Content-Type': 'application/json',
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
    'Access-Control-Allow-Headers': 'Content-Type, x-api-key'
}


def decimal_default(o):
    if isinstance(o, Decimal):
        return int(o) if o % 1 == 0 else float(o)
    raise TypeError


def respond(status, body):
    return {
        'statusCode': status,
        'headers': HEADERS,
        'body': json.dumps(body, default=decimal_default)
    }


def get_method(event):
    return (
        event.get('requestContext', {}).get('http', {}).get('method')
        or event.get('httpMethod', 'POST')
    ).upper()


def reenviar_a_backend(payload_dict):
    """Reenvía cada paquete GPS recibido al servidor Node.js vía Ngrok."""
    try:
        logger.info(f"Enviando POST a: {WEBHOOK_URL}")
        data = json.dumps(payload_dict, default=decimal_default).encode('utf-8')
        req = urllib.request.Request(
            WEBHOOK_URL,
            data=data,
            headers={
                'Content-Type': 'application/json',
                'x-api-key': WEBHOOK_SECRET,
                'ngrok-skip-browser-warning': 'true',
                'User-Agent': 'CostaBusLambda/1.0'
            },
            method='POST'
        )
        with urllib.request.urlopen(req, timeout=4) as response:
            logger.info(f"Webhook enviado al backend: HTTP {response.status}")
    except urllib.error.HTTPError as http_err:
        body = http_err.read().decode('utf-8', errors='ignore')
        logger.warning(f"Error HTTP {http_err.code} en webhook: {body[:200]}")
    except Exception as err:
        # Si tu laptop o Ngrok están apagados, no bloquea ni tira error al ESP32
        logger.warning(f"No se pudo reenviar al webhook (¿túnel apagado?): {err}")


def handle_get(event):
    params = event.get('queryStringParameters') or {}
    limit = int(params.get('limit', 50))
    num_camion = params.get('numCamion')

    if num_camion:
        result = table.query(
            KeyConditionExpression=Key('numCamion').eq(num_camion),
            ScanIndexForward=False,
            Limit=limit
        )
    else:
        result = table.scan(Limit=limit)

    return respond(200, result.get('Items', []))


def handle_post(event):
    if 'body' in event and event['body'] is not None:
        body_str = event['body'] if isinstance(event['body'], str) else json.dumps(event['body'])
        payload = json.loads(body_str, parse_float=Decimal)
    else:
        payload = json.loads(json.dumps(event), parse_float=Decimal)

    # Adaptar clave primaria para DynamoDB
    if 'device_id' in payload:
        payload['numCamion'] = payload.pop('device_id')

    # Fallback seguro para evitar errores de llave primaria en DynamoDB
    payload.setdefault('numCamion', 'ESP32_UNKNOWN')
    payload.setdefault('measurement_id', str(uuid.uuid4()))
    payload.setdefault('captured_at', datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'))

    # Limpiar valores nulos
    payload = {k: v for k, v in payload.items() if v is not None}

    logger.info(f"Camión {payload['numCamion']} | ID {payload['measurement_id']}")
    table.put_item(Item=payload)

    # Envío en tiempo real hacia tu servidor Costa Bus Tracker
    reenviar_a_backend(payload)

    return respond(200, {
        'message': 'Datos insertados correctamente en Bus-TrackerDB',
        'measurement_id': payload['measurement_id']
    })


def lambda_handler(event, context):
    try:
        method = get_method(event)
        if method == 'OPTIONS':
            return respond(200, {'status': 'ok'})
        if method == 'GET':
            return handle_get(event)
        if method == 'POST':
            return handle_post(event)
        return respond(405, {'error': 'Método no permitido'})
    except Exception as e:
        logger.error(f"Error procesando solicitud: {str(e)}")
        return respond(500, {'error': 'Error interno al procesar los datos'})